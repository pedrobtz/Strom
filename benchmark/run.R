# Run the R contestants on the test points from foundation.py and save every forecast.
# Usage, from the repository root: Rscript benchmark/run.R [number of processes]

suppressPackageStartupMessages(library(dplyr))
library(mirai)

out <- "benchmark/results"
source("benchmark/models.R")
args <- commandArgs(trailingOnly = TRUE)
workers <- if (length(args)) as.integer(args[1]) else 6

read_series <- function(kind) {
  d <- read.csv(file.path(out, paste0("series-", kind, ".csv")))
  d$time <- if (kind == "hourly") as.POSIXct(d$time, format = "%Y-%m-%dT%H:%MZ", tz = "UTC") else as.Date(d$time)
  d
}
series <- list(hourly = read_series("hourly"), daily = read_series("daily"))
steps <- c(hourly = 72, daily = 14)
origins <- read.csv(file.path(out, "origins.csv"))

daemons(workers)
invisible(everywhere({
  Sys.setenv(OMP_NUM_THREADS = 1)
  source("benchmark/models.R")
  series <<- series
}, series = series))

run <- function(tasks) {
  jobs <- mirai_map(tasks, \(kind, period, n, model, choice, steps) {
    d <- series[[kind]][seq_len(n), c("time", "y")] # nothing after the forecast is made
    started <- proc.time()[["elapsed"]]
    p <- fitters[[model]](d, steps, settings[[kind]][[model]][[choice]])
    stopifnot(all(dim(p) == c(steps, 3)), all(is.finite(p)))
    data.frame(kind, period, model, choice, n, h = seq_len(steps),
               p10 = p[, 1], p50 = p[, 2], p90 = p[, 3],
               seconds = proc.time()[["elapsed"]] - started)
  })
  done <- jobs[]
  bad <- vapply(done, is_error_value, logical(1))
  if (any(bad)) {
    print(cbind(tasks[bad, ], error = vapply(done[bad], \(e) substr(as.character(e), 1, 150), "")))
    stop(sum(bad), " forecasts failed")
  }
  bind_rows(done)
}

actuals <- bind_rows(lapply(names(series), \(k) {
  d <- series[[k]]
  data.frame(kind = k, t = seq_len(nrow(d)), time = format(d$time, if (k == "hourly") "%Y-%m-%dT%H:%MZ" else "%Y-%m-%d"),
             actual = ifelse(d$observed == 1, d$y, NA))
}))
pinball <- function(a, p, q) pmax(q * (a - p), (q - 1) * (a - p))
range_score <- function(a, p10, p50, p90) (pinball(a, p10, .1) + pinball(a, p50, .5) + pinball(a, p90, .9)) / 3

# 1. Choose the settings on the validation year.
choices <- bind_rows(lapply(names(settings), \(k) bind_rows(lapply(names(settings[[k]]), \(m) {
  data.frame(kind = k, model = m, choice = seq_along(settings[[k]][[m]]))
}))))
make_tasks <- \(which, picks) origins |>
  filter(period == which) |>
  inner_join(picks, by = "kind", relationship = "many-to-many") |>
  transmute(kind, period, n, model, choice, steps = unname(steps[kind]))

validation <- run(make_tasks("validation", choices))
tuning <- validation |>
  mutate(t = n + h) |>
  inner_join(actuals, by = c("kind", "t")) |>
  filter(!is.na(actual)) |>
  summarise(score = 100 * sum(range_score(actual, p10, p50, p90)) / sum(actual),
            error = 100 * mean(abs(p50 - actual) / actual), .by = c(kind, model, choice)) |>
  mutate(chosen = choice == choice[which.min(score)], .by = c(kind, model))
write.csv(mutate(tuning, across(c(score, error), \(v) round(v, 4))), file.path(out, "tuning.csv"), row.names = FALSE)
print(tuning)

# 2. Run the chosen settings once on the test year.
picks <- tuning |> filter(chosen) |> select(kind, model, choice)
test <- run(make_tasks("test", picks))
daemons(0)

everything <- bind_rows(test, semi_join(validation, picks, by = c("kind", "model", "choice")))
seconds <- everything |>
  distinct(kind, period, model, n, seconds) |>
  summarise(seconds = round(mean(seconds), 3), .by = c(kind, period, model)) |>
  bind_rows(read.csv(file.path(out, "seconds-chronos.csv")) |> mutate(model = "chronos"))
write.csv(seconds, file.path(out, "seconds.csv"), row.names = FALSE)

forecasts <- bind_rows(
  select(everything, kind, period, model, n, h, p10, p50, p90),
  read.csv(file.path(out, "forecasts-chronos.csv"))
)
# The plain average of the five contestants, decided before seeing any result.
average <- forecasts |>
  filter(model != "naive") |>
  summarise(across(c(p10, p50, p90), mean), .by = c(kind, period, n, h)) |>
  mutate(model = "average")
bind_rows(forecasts, average) |>
  mutate(t = n + h) |>
  left_join(actuals, by = c("kind", "t")) |>
  mutate(across(c(p10, p50, p90, actual), \(v) round(v, 1))) |>
  select(kind, period, model, n, h, time, p10, p50, p90, actual) |>
  write.csv(gzfile(file.path(out, "forecasts.csv.gz")), row.names = FALSE, quote = FALSE)
