# Compute every number on the modelling page and save them in modelling/data.json.
# Usage, from the repository root: Rscript modelling/prepare.R [number of processes]

suppressPackageStartupMessages({
  library(dplyr)
  library(mirai)
})
source("benchmark/models.R")
args <- commandArgs(trailingOnly = TRUE)
workers <- if (length(args)) as.integer(args[1]) else 6
quick <- "--quick" %in% args # two test points only, to try a change
ZONE <- "Europe/Zurich"
STEPS <- 14

# ---- ingest ----
# One table of hours, on one clock (UTC). A skipped hour becomes a visible NA.
read_hours <- function(name, column) {
  files <- Sys.glob(sprintf("data/%s-20*.csv", name))
  d <- bind_rows(lapply(files, read.csv))
  data.frame(time = as.POSIXct(d$time, format = "%Y-%m-%dT%H:%MZ", tz = "UTC"), value = d[[column]])
}
load <- read_hours("load", "mw")
warmth <- read_hours("temperature", "celsius")
hours <- data.frame(time = seq(min(load$time), max(load$time), by = 3600))
hours$mw <- load$value[match(hours$time, load$time)]
hours$day <- as.Date(hours$time, tz = ZONE)

# ---- clean ----
# Bridge gaps of up to six hours, add up complete days, then compare with the official totals.
gaps <- rle(is.na(hours$mw))
short <- rep(gaps$values & gaps$lengths <= 6, gaps$lengths)
line <- approx(hours$time[!is.na(hours$mw)], hours$mw[!is.na(hours$mw)], hours$time)$y
hours$used <- ifelse(short, line, hours$mw)

expected <- \(day) as.numeric(difftime(as.POSIXct(paste(day + 1, "00:00"), tz = ZONE),
                                       as.POSIXct(paste(day, "00:00"), tz = ZONE), units = "hours"))
days <- hours |> summarise(added = sum(used) / 1000, hours = n(), .by = day)
days$added[days$hours != expected(days$day)] <- NA
official <- read.csv("data/official-daily.csv") |> transmute(day = as.Date(date), official = gwh)
days <- full_join(days, official, by = "day") |> arrange(day)
days <- days[-1, ] # the data starts at 01:00 local time, so the first day is incomplete
replaced <- !is.na(days$official) & (is.na(days$added) | abs(days$added / days$official - 1) > 0.02)
days$gwh <- ifelse(replaced, days$official, days$added)
days <- filter(days, day <= max(day[!is.na(gwh)]))
replaced <- replaced[seq_len(nrow(days))]
# A day that no source covers is a straight line between its neighbours: the models need every day.
guessed <- is.na(days$gwh)
days$gwh <- approx(days$day[!guessed], days$gwh[!guessed], days$day)$y
stopifnot(all(diff(days$day) == 1), !anyNA(days$gwh))

warmth$day <- as.Date(warmth$time, tz = ZONE)
warm <- warmth |> summarise(celsius = mean(value), .by = day)
days$celsius <- warm$celsius[match(days$day, warm$day)]
stopifnot(!anyNA(days$celsius))
days <- cbind(days, calendar(days$day)[c("wday", "doy", "holiday", "bridge", "yearend", "type")])

# ---- outliers ----
# How unusual is each day, given what we expect? In units of the typical miss.
robust <- \(e) (e - median(e)) / mad(e)
month_of <- format(days$day, "%Y-%m")
year_curve <- list(doy = c(0.5, 366.5))
by_season <- gam(log(gwh) ~ s(doy, bs = "cc", k = 20), data = days, knots = year_curve)
by_calendar <- gam(log(gwh) ~ type + yearend + bridge + s(doy, bs = "cc", k = 20), data = days, knots = year_curve)
by_weather <- update(by_calendar, . ~ . + s(celsius, k = 8))
days$z_season <- robust(residuals(by_season))
days$z_calendar <- robust(residuals(by_calendar))
days$z_weather <- robust(residuals(by_weather))

# ---- patterns ----
# Typical load by hour, and how often the load is above each level. Medians, so that faulty
# hours do not matter. Holidays and the Christmas period are left out of the daily shapes.
local <- as.POSIXlt(hours$time, tz = ZONE)
hours$hour <- local$hour
hours$season <- c("winter", "winter", rep("between", 3), rep("summer", 3), rep("between", 3), "winter")[local$mon + 1]
hours$kind <- days$type[match(hours$day, days$day)]
hours$kind <- ifelse(hours$kind == "Holiday" | days$yearend[match(hours$day, days$day)] == 1, NA,
                     ifelse(hours$kind %in% c("Sat", "Sun"), as.character(hours$kind), "work"))
shape <- hours |> filter(!is.na(kind), !is.na(mw)) |> summarise(mw = median(mw), .by = c(season, kind, hour)) |> arrange(hour)
profile <- lapply(split(shape, shape$season), \(s) lapply(split(s$mw, s$kind), round))
duration <- round(unname(quantile(hours$mw, 1 - 0:100 / 100, na.rm = TRUE)))

# ---- explore ----
memory <- function(x) as.numeric(acf(x, lag.max = 28, plot = FALSE)$acf)[-1]
memories <- list(raw = memory(log(days$gwh)), calendar = memory(residuals(by_calendar)),
                 weather = memory(residuals(by_weather)))

# ---- build ----
# Every combination of five ingredients, refitted at each test point of the benchmark with
# only the days before it. Weather: measured for 7 days ahead, the seasonal normal after that.
parts <- c(week = "wday7", season = "s(doy, bs = \"cc\", k = 20)", holidays = "off + yearend + bridge",
           temperature = "s(celsius, k = 8) + s(slow, k = 8)")

build <- function(n, use, days, parts, steps) {
  past <- seq_len(n)
  to <- n + seq_len(steps)
  d <- days[c(past, to), ]
  waves_of_year <- cbind(1, waves(d$doy, 365.25, 1:3))
  normal <- drop(waves_of_year %*% lm.fit(waves_of_year[past, ], d$celsius[past])$coefficients)
  far <- seq_len(nrow(d)) > n + 7
  d$celsius[far] <- normal[far]
  d$slow <- (d$celsius + lag(d$celsius, default = d$celsius[1]) + lag(d$celsius, 2, default = d$celsius[1])) / 3
  d$wday7 <- factor(d$wday)
  d$off <- as.integer(d$holiday == 1)
  train <- tail(d[past, ], 8 * 365)
  formula <- as.formula(paste("log(gwh) ~", paste(c("1", parts[use]), collapse = " + ")))
  fit <- gam(formula, data = train, method = "REML", knots = list(doy = c(0.5, 366.5)))
  left <- tail(residuals(fit), 365)
  mean <- as.numeric(predict(fit, d[to, ]))
  errors <- arima(left, order = c(2, 0, 0), seasonal = list(order = c(1, 0, 0), period = 7), method = "CSS")
  p <- predict(errors, steps)
  plain <- normal_bands(mean, rep(sqrt(mean(left^2)), steps))
  recent <- normal_bands(mean + as.numeric(p$pred), as.numeric(p$se))
  list(plain = plain, recent = recent)
}

# ---- run ----
bench <- read.csv("benchmark/results/forecasts.csv.gz") |> filter(kind == "daily")
origins <- bench |> filter(h == 1, model == "naive") |> transmute(period, n, day = as.Date(time)) |> arrange(day)
if (quick) origins <- origins[c(1, 88), ]
combos <- lapply(0:15, \(i) names(parts)[bitwAnd(i, 2^(0:3)) > 0])
tasks <- expand.grid(origin = seq_len(nrow(origins)), combo = seq_along(combos))
daemons(workers)
invisible(everywhere({
  Sys.setenv(OMP_NUM_THREADS = 1)
  suppressPackageStartupMessages(library(dplyr))
  source("benchmark/models.R")
}))
jobs <- mirai_map(tasks, \(origin, combo) {
  build(match(starts[origin], days$day) - 1, combos[[combo]], days, parts, STEPS)
}, build = build, days = days, parts = parts, combos = combos, starts = origins$day, STEPS = STEPS)
built <- jobs[]
daemons(0)
bad <- vapply(built, is_error_value, logical(1))
if (any(bad)) stop(sum(bad), " fits failed, first: ", as.character(built[bad][[1]]))

# ---- save ----
# built[[k]]: combination k - 1 (1 week, 2 season, 4 holidays, 8 temperature, 16 recent errors),
# as one list per test point of p10, p50, p90 for 14 days.
as_rows <- \(m) unname(split(round(m, 1), col(m)))
by_combo <- lapply(c("plain", "recent"), \(kind) lapply(seq_along(combos), \(k) {
  lapply(which(tasks$combo == k), \(i) as_rows(built[[i]][[kind]]))
}))
models <- c("naive", "ets", "arima", "gam", "lightgbm", "chronos")
bench <- filter(bench, n %in% origins$n)
bench <- arrange(bench, match(n, origins$n), h)
stopifnot(all(table(bench$model) == nrow(origins) * STEPS))
actual <- bench |> filter(model == "naive") |> pull(actual)
forecasts <- lapply(setNames(models, models), \(m) {
  b <- filter(bench, model == m)
  lapply(split(b, factor(b$n, origins$n)), \(o) as_rows(as.matrix(o[c("p10", "p50", "p90")]))) |> unname()
})

# The hours of the oddest days, next to the same weekday a week earlier.
odd <- days |> slice_max(abs(z_calendar), n = 80)
gone <- \(day) round(hours$mw[hours$day == day])
shapes <- lapply(odd$day, \(day) list(gone(day), gone(day - 7)))
names(shapes) <- odd$day

share <- \(m, x) round(100 * (exp(coef(m)[[x]]) - 1), 1)
slope <- function(from, to) {
  new <- days[rep(1, 2), ]
  new$celsius <- c(from, to)
  p <- predict(by_weather, new)
  round(100 * (exp((p[2] - p[1]) / (to - from)) - 1), 2)
}
facts <- list(
  snapshot = max(days$day), first = min(days$day), days = nrow(days), hours = sum(!is.na(hours$mw)),
  missing_hours = sum(is.na(hours$mw)), bridged_hours = sum(short),
  replaced = lapply(which(replaced), \(i) list(day = days$day[i], added = round(days$added[i]), official = days$official[i])),
  guessed = I(days$day[guessed]),
  implausible = c(2500, 13500), mean = round(mean(days$gwh)),
  weekend = c(share(by_weather, "typeSat"), share(by_weather, "typeSun")), holiday = share(by_weather, "typeHoliday"),
  bridge = share(by_weather, "bridge"), cold = unname(slope(-5, 10)), hot = unname(slope(22, 26)),
  explained = round(100 * c(summary(by_season)$r.sq, summary(by_calendar)$r.sq, summary(by_weather)$r.sq)),
  spikes = hours |> mutate(jump = abs(log(mw / sqrt(lag(mw) * lead(mw))))) |> filter(jump > 0.15) |>
    count(year = format(time, "%Y"), name = "hours")
)
jsonlite::write_json(
  list(
    facts = facts,
    days = list(first = min(days$day), gwh = round(days$gwh, 1), added = round(days$added, 1), celsius = round(days$celsius, 1),
                type = as.integer(days$type) - 1, wday = days$wday, bridge = which(days$bridge == 1) - 1, yearend = which(days$yearend == 1) - 1,
                z_season = round(days$z_season, 1), z_calendar = round(days$z_calendar, 1), z_weather = round(days$z_weather, 1)),
    profile = profile, duration = duration,
    shapes = shapes, memory = lapply(memories, round, 3),
    origins = list(day = origins$day, period = origins$period, actual = unname(split(actual, rep(seq_len(nrow(origins)), each = STEPS)))),
    built = c(by_combo[[1]], by_combo[[2]]), forecasts = forecasts,
    leaderboard = jsonlite::read_json("data/leaderboard.json")$ranking$daily
  ),
  "modelling/data.json", auto_unbox = TRUE, na = "null", digits = NA
)
cat("saved", round(file.size("modelling/data.json") / 1e6, 2), "MB\n")
