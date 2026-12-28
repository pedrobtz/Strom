"""A small Transformer for daily load, trained on Strom's own data.

It reads the last 56 days of load, temperature and calendar, and forecasts up to 21 days.
Three networks with different random starts are averaged, because single ones differ.
data/transformer/YYYY-MM-DD.pt holds the three as trained on the data up to that day. Older
files are kept for as long as the slider needs them, so past days can be simulated with the
networks of that time.

Usage:
  transformer.py            once the newest file is 30 days old: train on, with the newest data
  transformer.py --test     do that training now, but save nothing
  transformer.py --rebuild  train from the start, month by month (about 15 minutes)
"""

import argparse
import math

import numpy as np
import pandas as pd
import torch
from torch import nn

import temperature
from forecast import DATA, ZONE, history, load_series

FOLDER = DATA / "transformer"
SEEDS = 3
STEPS_AHEAD = 21
CONTEXT = 56
WEATHER_DAYS = 7  # beyond this the seasonal normal is used, in training too
WIDTH, DROPOUT = 64, 0.2
FIRST_ROUND, MONTHLY_ROUND = 1000, 100  # training steps, chosen on the year before the two-year test
RETRAIN = pd.Timedelta(days=30)
MONTHLY_WINDOW = 3 * 365  # days of data for the monthly training
KEEP = pd.Timedelta(days=140)  # the slider's 90 days, a month before that, and some room
LEVELS = [0.1, 0.5, 0.9]


# ---- calendar: the same days as in benchmark/models.R ----
def easter(year):
    a, b, c = year % 19, year // 100, year % 100
    h = (19 * a + b - b // 4 - (b - (b + 8) // 25 + 1) // 3 + 15) % 30
    k = (32 + 2 * (b % 4) + 2 * (c // 4) - h - c % 4) % 7
    m = (a + 11 * h + 22 * k) // 451
    total = h + k - 7 * m + 114
    return pd.Timestamp(year, total // 31, total % 31 + 1)


def holidays(years):
    fixed = [(1, 1), (1, 2), (8, 1), (12, 25), (12, 26)]
    moving = [-2, 1, 39, 50]  # Good Friday, Easter Monday, Ascension, Whit Monday
    return pd.DatetimeIndex([
        day for y in years
        for day in [*(pd.Timestamp(y, m, d) for m, d in fixed), *(easter(y) + pd.Timedelta(days=n) for n in moving)]
    ])


def calendar(days):
    """One row per day: weekday, season, public holiday, bridge day, end of the year."""
    free = holidays(range(days[0].year - 1, days[-1].year + 2))
    one = pd.Timedelta(days=1)
    off = lambda x: x.isin(free) | (x.dayofweek >= 5)  # noqa: E731
    bridge = ~off(days) & off(days - one) & off(days + one) & ((days - one).isin(free) | (days + one).isin(free))
    yearend = ((days.month == 12) & (days.day >= 24)) | ((days.month == 1) & (days.day <= 2))
    week, year = 2 * np.pi * (days.dayofweek + 1) / 7, 2 * np.pi * days.dayofyear / 365.25
    return np.column_stack([
        np.sin(week), np.cos(week), days.dayofweek == 6, days.dayofweek == 5,
        np.sin(year), np.cos(year), np.sin(2 * year), np.cos(2 * year), days.isin(free), bridge, yearend,
    ]).astype(np.float32)


# ---- inputs ----
class Inputs:
    """`load` is daily without gaps. `celsius` covers it and the days ahead, NaN where unknown."""

    def __init__(self, load, celsius, observed=None):
        self.n = len(load)
        days = pd.date_range(load.index[0], periods=self.n + STEPS_AHEAD, freq="D")
        celsius = celsius.reindex(days).to_numpy(float)
        year = 2 * np.pi * days.dayofyear.to_numpy() / 365.25
        waves = np.column_stack([np.ones(len(days)), *(f(i * year) for i in (1, 2, 3) for f in (np.sin, np.cos))])
        seen = ~np.isnan(celsius[: self.n])
        normal = waves @ np.linalg.lstsq(waves[: self.n][seen], celsius[: self.n][seen], rcond=None)[0]
        tensor = lambda x: torch.tensor(np.asarray(x, dtype=np.float32))  # noqa: E731
        self.load = tensor(np.log(load.to_numpy(float)))
        self.observed = tensor(np.ones(self.n) if observed is None else observed)
        self.calendar = tensor(calendar(days))
        self.normal = tensor(normal / 10 - 1)
        self.celsius = tensor(np.where(np.isnan(celsius), normal, celsius) / 10 - 1)

    def rows(self, n, weather_days=None):
        """What is known after `n` days, for a batch of n: past, days ahead, and last week's mean."""
        ahead = torch.arange(1, STEPS_AHEAD + 1)
        past = (n - 1)[:, None] + torch.arange(-CONTEXT + 1, 1)
        future = (n - 1)[:, None] + ahead
        same = (n - 1)[:, None] + ahead - 7 * torch.ceil(ahead / 7).long()  # that weekday, last known week
        level = self.load[past][:, -7:].mean(1, keepdim=True)
        celsius = self.celsius[future]
        if weather_days is not None:
            celsius = torch.where(ahead > weather_days, self.normal[future], celsius)
        encoder = torch.cat([
            ((self.load[past] - level) * 5)[..., None], self.celsius[past][..., None], self.calendar[past]
        ], -1)
        weeks = torch.stack([(self.load[same - 7 * i] - level) * 5 for i in (0, 1)], -1)
        step = (ahead / STEPS_AHEAD)[None, :, None].expand(len(n), -1, 1)
        decoder = torch.cat([
            weeks, celsius[..., None], step, self.calendar[future], self.calendar[same][..., -3:]
        ], -1)
        return encoder, decoder, level


class Network(nn.Module):
    def __init__(self):
        super().__init__()
        inputs = 11  # columns of the calendar
        self.past = nn.Linear(inputs + 2, WIDTH)
        self.future = nn.Linear(inputs + 7, WIDTH)
        self.past_place = nn.Parameter(torch.randn(CONTEXT, WIDTH) * 0.02)
        self.future_place = nn.Parameter(torch.randn(STEPS_AHEAD, WIDTH) * 0.02)
        shape = dict(d_model=WIDTH, nhead=4, dim_feedforward=2 * WIDTH, dropout=DROPOUT,
                     batch_first=True, norm_first=True, activation="gelu")
        self.encoder = nn.TransformerEncoder(nn.TransformerEncoderLayer(**shape), 2, enable_nested_tensor=False)
        self.decoder = nn.TransformerDecoder(nn.TransformerDecoderLayer(**shape), 2)
        self.out = nn.Sequential(nn.LayerNorm(WIDTH), nn.Linear(WIDTH, 3))

    def forward(self, encoder, decoder):
        """Return p10, p50, p90 of log load, relative to last week's mean."""
        memory = self.encoder(self.past(encoder) + self.past_place)
        z = self.out(self.decoder(self.future(decoder) + self.future_place, memory)) / 5
        middle = z[..., 1] + decoder[..., 0] / 5  # a change from the same weekday of last week
        below, above = (nn.functional.softplus(z[..., i] * 5) / 50 for i in (0, 2))
        return torch.stack([middle - below, middle, middle + above], -1)


# ---- training and forecasting ----
def train(network, data, first, steps, rate, rng):
    """Train on forecasts made after `first` days or later, on all days that are known."""
    network.train()
    levels = torch.tensor(LEVELS)
    optimizer = torch.optim.AdamW(network.parameters(), lr=rate, weight_decay=0.01)
    schedule = torch.optim.lr_scheduler.LambdaLR(
        optimizer, lambda i: min(1, (i + 1) / 100) * 0.5 * (1 + math.cos(math.pi * min(1, i / steps)))
    )
    for _ in range(steps):
        n = torch.tensor(rng.integers(first, data.n - STEPS_AHEAD + 1, 64))
        encoder, decoder, level = data.rows(n, WEATHER_DAYS)
        target = (n - 1)[:, None] + torch.arange(1, STEPS_AHEAD + 1)
        gap = (data.load[target] - level)[..., None] - network(encoder, decoder)
        known = data.observed[target][..., None]
        loss = (torch.maximum(levels * gap, (levels - 1) * gap) * known).sum() / (3 * known.sum())
        optimizer.zero_grad()
        loss.backward()
        nn.utils.clip_grad_norm_(network.parameters(), 1.0)
        optimizer.step()
        schedule.step()


def start(data, seed):
    torch.manual_seed(seed)
    network = Network()
    train(network, data, CONTEXT + 21, FIRST_ROUND, 1e-3, np.random.default_rng(seed))
    return network


def train_on(network, data, seed):
    """The monthly training: carry on with the last three years."""
    torch.manual_seed(1000 * data.n + seed)
    first = max(CONTEXT + 21, data.n - MONTHLY_WINDOW)
    train(network, data, first, MONTHLY_ROUND, 1e-3 / 3, np.random.default_rng([data.n, seed]))


def predict(networks, load, celsius, steps):
    """Return (steps, [p10, p50, p90]), the mean of the networks."""
    if steps > STEPS_AHEAD:
        raise ValueError(f"cannot forecast {steps} days ahead, only {STEPS_AHEAD}")
    data = Inputs(load, celsius)
    encoder, decoder, level = data.rows(torch.tensor([data.n]))
    bands = []
    with torch.no_grad():
        for network in networks:
            network.eval()
            bands.append(np.exp((network(encoder, decoder) + level[..., None]).numpy()[0].astype(float)))
    return np.sort(np.mean(bands, axis=0), axis=1)[:steps]


# ---- saved networks ----
def saved():
    return {pd.Timestamp(path.stem): path for path in sorted(FOLDER.glob("*.pt"))}


def load_networks(until):
    """The newest networks trained on no later day than `until`."""
    usable = [day for day in saved() if day <= until]
    if not usable:
        raise ValueError(f"no trained networks from before {until:%Y-%m-%d}")
    networks = []
    for state in torch.load(saved()[max(usable)], weights_only=True):
        network = Network()
        network.load_state_dict({name: value.float() for name, value in state.items()})
        networks.append(network)
    return networks


def save_networks(networks, day):
    FOLDER.mkdir(exist_ok=True)
    # Half precision: half the size, and no visible difference in the forecasts.
    torch.save([{k: v.half() for k, v in n.state_dict().items()} for n in networks], FOLDER / f"{day:%Y-%m-%d}.pt")
    for old, path in saved().items():
        if day - old > KEEP:
            path.unlink()


def training_data():
    daily = load_series()["daily"]
    local = temperature.read_past().tz_convert(ZONE)
    day = local.index.tz_localize(None).normalize()
    celsius = local.groupby(day).mean()[local.groupby(day).size() >= 23]
    return history(daily), celsius, daily.notna()


def until(load, celsius, observed, day):
    load = load.loc[:day]
    return Inputs(load, celsius.loc[:day], observed.reindex(load.index).to_numpy(float))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--rebuild", action="store_true")
    parser.add_argument("--test", action="store_true")
    args = parser.parse_args()
    torch.set_num_threads(4)
    load, celsius, observed = training_data()
    newest = load.index[-1]
    if args.rebuild:
        # As in the two-year test: one long training, then a short one for every month since.
        days = pd.date_range(end=newest, periods=25, freq=RETRAIN)
        networks = [start(until(load, celsius, observed, days[0]), seed) for seed in range(SEEDS)]
        for day in days[1:]:
            for seed, network in enumerate(networks):
                train_on(network, until(load, celsius, observed, day), seed)
            if newest - day <= KEEP:
                save_networks(networks, day)
            print(f"trained up to {day:%Y-%m-%d}", flush=True)
        return
    last = max(saved())
    if newest - last < RETRAIN and not args.test:
        print(f"Trained up to {last:%Y-%m-%d}, not due yet")
        return
    networks = load_networks(last)
    for seed, network in enumerate(networks):
        train_on(network, until(load, celsius, observed, newest), seed)
    if args.test:
        if not all(torch.isfinite(p).all() for n in networks for p in n.parameters()):
            raise SystemExit("The training failed")
        print("The monthly training works")
        return
    save_networks(networks, newest)
    print(f"Trained on, up to {newest:%Y-%m-%d}")


if __name__ == "__main__":
    main()
