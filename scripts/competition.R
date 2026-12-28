# The R entrants of the live competition, called by competition.py.
# Usage: Rscript scripts/competition.R <folder with jobs> <part> <number of parts>
#
# Settings are frozen: the ones chosen in the benchmark. LightGBM also knows bridge days, and
# competition.py makes its range wider. To change a model, also raise
# its version in competition.py, so that it starts a new record.

source("benchmark/models.R")
entrants <- list(
  naive = list(hourly = list(), daily = list()),
  gam = list(hourly = list(window = 2 * 8760, k = 12), daily = list(window = 8 * 365, k = 20)),
  lightgbm = list(
    hourly = list(window = 4 * 8760, leaves = 63, leaf_size = 200, rounds = 200),
    daily = list(window = 7 * 365, leaves = 31, leaf_size = 100, rounds = 200)
  )
)

REASONS <- c("season", "calendar", "recent", "temperature")

# The same model with three temperature columns added.
entrants$lightgbm_temperature <- entrants$lightgbm
# `slow`: how much past temperature is averaged, because buildings react slowly.
entrants$gam_temperature <- list(hourly = list(window = 4 * 8760, slow = 48), daily = list(window = 8 * 365, slow = 3))

args <- commandArgs(trailingOnly = TRUE)
folder <- args[1]
jobs <- read.csv(file.path(folder, "jobs.csv"))
jobs <- jobs[(seq_len(nrow(jobs)) - 1) %% as.integer(args[3]) == as.integer(args[2]), ]
series <- list()
for (kind in unique(jobs$kind)) {
  d <- read.csv(file.path(folder, paste0(kind, ".csv")))
  d$time <- if (kind == "hourly") as.POSIXct(d$time, format = "%Y-%m-%dT%H:%MZ", tz = "UTC") else as.Date(d$time)
  series[[kind]] <- d
}

celsius <- \(job) read.csv(file.path(folder, paste0("temperature-", job, ".csv")))$celsius

rows <- list()
why <- list()
for (i in seq_len(nrow(jobs))) {
  job <- jobs[i, ]
  known <- series[[job$kind]][seq_len(job$n), ]
  for (model in strsplit(job$models, " ")[[1]]) {
    # One failing model must not stop the others.
    tryCatch({
      setting <- entrants[[model]][[job$kind]]
      p <- if (model == "lightgbm") {
        fit_lightgbm(known, job$steps, setting, bridge = TRUE)
      } else if (model == "lightgbm_temperature") {
        fit_lightgbm(known, job$steps, setting, celsius(job$job), bridge = TRUE)
      } else if (model == "gam_temperature") {
        fit_gam_temperature(known, job$steps, setting, celsius(job$job))
      } else {
        fitters[[model]](known, job$steps, setting)
      }
      stopifnot(all(dim(p) == c(job$steps, 3)), all(is.finite(p)))
      rows[[length(rows) + 1]] <- data.frame(
        job = job$job, model = model, h = seq_len(job$steps), p10 = p[, 1], p50 = p[, 2], p90 = p[, 3]
      )
      if (!is.null(attr(p, "why"))) {
        w <- as.data.frame(attr(p, "why"))
        w$temperature <- if (is.null(w$temperature)) NA else w$temperature
        why[[length(why) + 1]] <- cbind(job = job$job, model = model, h = seq_len(job$steps), w[c("level", REASONS)])
      }
    }, error = \(e) cat(sprintf("::warning::%s (%s) failed: %s\n", model, job$kind, conditionMessage(e))))
  }
}
if (length(rows)) write.csv(do.call(rbind, rows), file.path(folder, paste0("out-", args[2], ".csv")), row.names = FALSE)
if (length(why)) write.csv(do.call(rbind, why), file.path(folder, paste0("why-", args[2], ".csv")), row.names = FALSE, na = "")
