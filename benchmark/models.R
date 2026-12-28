# The R contestants. Each function takes the known past `d` (columns time, y), the
# number of steps ahead and one setting, and returns a matrix with p10, p50, p90.
# Everything is fitted on log load, so effects are percentages.

suppressPackageStartupMessages(library(mgcv))

Q <- c(0.1, 0.5, 0.9)

# ---- calendar ----
easter <- function(y) {
  a <- y %% 19; b <- y %/% 100; c <- y %% 100
  h <- (19 * a + b - b %/% 4 - (b - (b + 8) %/% 25 + 1) %/% 3 + 15) %% 30
  l <- (32 + 2 * (b %% 4) + 2 * (c %/% 4) - h - c %% 4) %% 7
  m <- (a + 11 * h + 22 * l) %/% 451
  k <- h + l - 7 * m + 114
  as.Date(sprintf("%d-%02d-%02d", y, k %/% 31, k %% 31 + 1))
}

swiss_holidays <- function(years) {
  fixed <- c("01-01", "01-02", "08-01", "12-25", "12-26")
  moving <- c(-2, 1, 39, 50) # Good Friday, Easter Monday, Ascension, Whit Monday
  as.Date(unlist(lapply(years, \(y) c(as.Date(paste0(y, "-", fixed)), easter(y) + moving))))
}

# A bridge day is a working day alone between a holiday and a weekend: many people take it off.
is_bridge <- function(date) {
  years <- as.POSIXlt(date)$year + 1900
  holidays <- swiss_holidays((min(years) - 1):(max(years) + 1))
  off <- \(x) x %in% holidays | as.POSIXlt(x)$wday %in% c(0, 6)
  !off(date) & off(date - 1) & off(date + 1) & ((date - 1) %in% holidays | (date + 1) %in% holidays)
}

calendar <- function(time) {
  hourly <- inherits(time, "POSIXct")
  local <- if (hourly) as.POSIXlt(time, tz = "Europe/Zurich") else as.POSIXlt(time, tz = "UTC")
  date <- as.Date(sprintf("%d-%02d-%02d", local$year + 1900, local$mon + 1, local$mday))
  years <- unique(local$year + 1900)
  day <- c("Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat")[local$wday + 1]
  holiday <- date %in% swiss_holidays(years)
  md <- format(date, "%m-%d")
  data.frame(
    hour = local$hour,
    wday = local$wday,
    doy = local$yday + 1,
    holiday = as.integer(holiday),
    bridge = as.integer(is_bridge(date)),
    yearend = as.integer(md >= "12-24" | md <= "01-02"),
    type = factor(ifelse(holiday, "Holiday", day),
                  levels = c("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun", "Holiday"))
  )
}

ahead <- function(d, steps) {
  by <- if (inherits(d$time, "POSIXct")) 3600 else 1
  d$time[nrow(d)] + by * seq_len(steps)
}

normal_bands <- function(mean, sd) exp(sapply(Q, \(q) mean + qnorm(q) * sd))

# ---- naive ----
# Repeat last week. The range comes from how wrong that was over the past year.
fit_naive <- function(d, steps, setting) {
  season <- if (inherits(d$time, "POSIXct")) 168 else 7
  y <- log(d$y); n <- length(y)
  mid <- y[n - season + (seq_len(steps) - 1) %% season + 1]
  past <- tail(seq_len(n), if (season == 168) 8760 else 365)
  bands <- sapply(seq_len(steps), \(h) {
    back <- season * ceiling(h / season)
    quantile(y[past] - y[past - back], Q[c(1, 3)])
  })
  exp(cbind(mid + bands[1, ], mid, mid + bands[2, ]))
}

# ---- ets ----
# Exponential smoothing. Hourly load has two seasons, so STL removes them first.
fit_ets <- function(d, steps, setting) {
  suppressPackageStartupMessages({
    library(fable)
    library(feasts)
    library(tsibble)
  })
  hourly <- inherits(d$time, "POSIXct")
  x <- as_tsibble(tail(d[c("time", "y")], setting$window), index = time)
  model <- if (hourly) {
    decomposition_model(
      STL(log(y) ~ season(24) + season(168), robust = TRUE),
      ETS(season_adjust ~ season("N"))
    )
  } else {
    ETS(log(y) ~ season("A", period = 7))
  }
  fc <- x |> model(m = model) |> forecast(h = steps)
  sapply(Q, \(q) quantile(fc$y, q))
}

# ---- arima ----
# Regression on calendar waves (Fourier terms) and holidays, with ARIMA errors.
waves <- function(position, period, k) {
  do.call(cbind, lapply(k, \(i) cbind(sinpi(2 * i * position / period), cospi(2 * i * position / period))))
}

arima_inputs <- function(time, k) {
  cal <- calendar(time)
  extra <- cbind(cal$holiday, cal$yearend)
  if (inherits(time, "POSIXct")) {
    daytime <- as.integer(cal$hour >= 6 & cal$hour < 20)
    x <- cbind(waves(cal$wday * 24 + cal$hour, 168, k), extra, cal$holiday * daytime)
  } else {
    x <- cbind(waves(cal$wday, 7, 1:3), waves(cal$doy, 365.25, k), extra)
  }
  x
}

fit_arima <- function(d, steps, setting) {
  d <- tail(d, setting$window)
  x <- arima_inputs(d$time, setting$k)
  keep <- apply(x, 2, sd) > 0 # a short window may hold no holiday
  x <- x[, keep, drop = FALSE]
  new <- arima_inputs(ahead(d, steps), setting$k)[, keep, drop = FALSE]
  season <- list(order = setting$seasonal, period = if (inherits(d$time, "POSIXct")) 24 else 7)
  fit <- arima(log(d$y), order = setting$order, seasonal = season, xreg = x, method = setting$method)
  p <- predict(fit, steps, newxreg = new)
  normal_bands(as.numeric(p$pred), as.numeric(p$se))
}

# ---- gam ----
# Smooth curves for time of day and year, by type of day; recent errors carry forward.
fit_gam <- function(d, steps, setting) {
  hourly <- inherits(d$time, "POSIXct")
  d <- tail(d, setting$window)
  train <- cbind(y = log(d$y), calendar(d$time))
  new <- calendar(ahead(d, steps))
  if (hourly) {
    fit <- bam(
      y ~ type + yearend + s(hour, by = type, bs = "cc", k = 16) + s(doy, bs = "cc", k = setting$k) +
        ti(hour, doy, bs = "cc", k = c(12, 8)),
      data = train, discrete = TRUE, knots = list(hour = c(0, 24), doy = c(0.5, 366.5))
    )
  } else {
    fit <- gam(y ~ type + yearend + s(doy, bs = "cc", k = setting$k),
               data = train, method = "REML", knots = list(doy = c(0.5, 366.5)))
  }
  left <- tail(residuals(fit), if (hourly) 24 * 7 * 8 else 365)
  season <- list(order = c(1, 0, 0), period = if (hourly) 24 else 7)
  errors <- arima(left, order = c(2, 0, 0), seasonal = season, method = "CSS")
  p <- predict(errors, steps)
  normal_bands(as.numeric(predict(fit, new)) + as.numeric(p$pred), as.numeric(p$se))
}

# ---- adjusting gam ----
# A GAM with temperature whose effects keep adjusting: a Kalman filter updates their weights
# with every new day. Hourly load gets one GAM per hour of the day. The idea is from the
# winners of a load forecasting competition after Covid (https://arxiv.org/abs/2110.00334).
# `temperature` covers the known past and the steps ahead (NA beyond the forecast).
fit_gam_temperature <- function(d, steps, setting, temperature) {
  hourly <- inherits(d$time, "POSIXct")
  n <- nrow(d)
  stopifnot(length(temperature) == n + steps, nrow(d) >= setting$window)
  cal <- calendar(c(d$time, ahead(d, steps)))
  cal$temp <- temperature
  sums <- c(0, cumsum(ifelse(is.na(temperature), 0, temperature)))
  i <- seq_along(temperature)
  cal$slow <- (sums[i + 1] - sums[pmax(i - setting$slow, 0) + 1]) / pmin(i, setting$slow)
  past <- (n - setting$window + 1):n
  train <- cbind(y = log(d$y[past]), cal[past, ])
  new <- cal[n + seq_len(steps), ]
  weather <- y ~ type + yearend + bridge + s(doy, bs = "cc", k = 12) + s(temp, k = 8) + s(slow, k = 8)
  if (hourly) {
    mean <- numeric(steps)
    errors <- numeric(nrow(train))
    for (hour in 0:23) {
      rows <- train$hour == hour
      wanted <- new$hour == hour
      if (!any(wanted)) wanted <- 1 # its errors are still needed
      fit <- adjusting_gam(weather, train[rows, ], new[wanted, ], lag = 2, method = "GCV.Cp")
      if (is.logical(wanted)) mean[wanted] <- fit$mean
      errors[rows] <- fit$errors
    }
    return(carry_errors(mean, errors, 24 * 7 * 8, 24))
  }
  # Beyond the weather forecast, a GAM without temperature is better than the seasonal normal.
  season <- y ~ type + yearend + bridge + s(doy, bs = "cc", k = 20)
  fit <- adjusting_gam(season, train, new, lag = 7, method = "REML")
  p <- carry_errors(fit$mean, fit$errors, 365, 7)
  near <- which(!is.na(new$temp))
  if (length(near)) {
    fit <- adjusting_gam(weather, train, new[near, ], lag = 7, method = "REML")
    p[near, ] <- carry_errors(fit$mean, fit$errors, 365, 7)
  }
  p
}

# Fit the GAM, then let the weights of its effects move. How fast is chosen on the last two
# years: the speed that would have forecast best `lag` days ahead.
adjusting_gam <- function(formula, train, new, lag, method) {
  fit <- gam(formula, data = train, method = method, knots = list(doy = c(0.5, 366.5)))
  effects <- predict(fit, train, type = "terms")
  centre <- colMeans(effects)
  spread <- apply(effects, 2, sd)
  keep <- spread > 1e-8
  scaled <- \(e) cbind(1, scale(e[, keep, drop = FALSE], centre[keep], spread[keep]))
  x <- scaled(effects)
  start <- c(attr(effects, "constant") + sum(centre[keep]), spread[keep])
  runs <- lapply(c(0, 10^(-6:-1)), \(speed) kalman(train$y, x, start, fit$sig2, speed))
  recent <- tail(seq_len(nrow(train))[-seq_len(lag)], 730)
  best <- runs[[which.min(sapply(runs, \(run) {
    sum((train$y[recent] - rowSums(x[recent, ] * run$weights[recent - lag, ]))^2)
  }))]]
  list(mean = drop(scaled(predict(fit, new, type = "terms")) %*% best$weights[nrow(x), ]), errors = best$errors)
}

# y = weights * x + noise, where the weights take a random step every day.
kalman <- function(y, x, start, noise, speed) {
  weight <- start
  P <- diag(noise, length(start))
  step <- diag(speed * noise, length(start))
  weights <- matrix(0, length(y), length(start))
  errors <- numeric(length(y))
  for (i in seq_along(y)) {
    P <- P + step
    Px <- drop(P %*% x[i, ])
    total <- sum(x[i, ] * Px) + noise
    errors[i] <- y[i] - sum(x[i, ] * weight)
    weight <- weight + Px * errors[i] / total
    P <- P - tcrossprod(Px) / total
    weights[i, ] <- weight
  }
  list(weights = weights, errors = errors)
}

# Recent errors carry forward, and give the range.
carry_errors <- function(mean, errors, window, period) {
  season <- list(order = c(1, 0, 0), period = period)
  model <- arima(tail(errors, window), order = c(2, 0, 0), seasonal = season, method = "CSS")
  p <- predict(model, length(mean))
  normal_bands(mean + as.numeric(p$pred), as.numeric(p$se))
}

# ---- lightgbm ----
# Boosted trees that predict load relative to the last week's mean, one per quantile.
tree_rows <- function(y, cal, n, h) {
  # n: values known at each forecast; h: steps ahead. Only y[1..n] is used.
  hourly <- length(unique(cal$hour)) > 1
  day <- if (hourly) 24 else 1
  week <- 7 * day
  sums <- c(0, cumsum(y))
  mean_last <- \(k) (sums[n + 1] - sums[n + 1 - k]) / k
  level <- mean_last(week)
  t <- n + h
  same <- t - week * ceiling(h / week)
  x <- cbind(
    h = h, hour = cal$hour[t], wday = cal$wday[t], doy = cal$doy[t],
    holiday = cal$holiday[t], yearend = cal$yearend[t],
    was_holiday = cal$holiday[same],
    last = y[n] - level, day = mean_last(day) - level, month = mean_last(4 * week) - level,
    week1 = y[same] - level, week2 = y[same - week] - level, week3 = y[same - 2 * week] - level,
    year = y[t - 52 * week] - (sums[n + 1 - 52 * week] - sums[n + 1 - 53 * week]) / week
  )
  list(x = x, level = level)
}

# Temperature at each step, its recent mean (buildings react slowly), and how that compares
# with the last week. Beyond 7 days only the seasonal normal is used, in training too.
temperature_rows <- function(temperature, cal, known, n, h) {
  day <- if (length(unique(cal$hour)) > 1) 24 else 1
  waves_of_year <- cbind(1, waves(cal$doy, 365.25, 1:3))
  past <- seq_len(known)
  normal <- drop(waves_of_year %*% lm.fit(waves_of_year[past, ], temperature[past])$coefficients)
  temperature <- ifelse(is.na(temperature), normal, temperature)
  trailing <- \(k) {
    sums <- c(0, cumsum(temperature)); i <- seq_along(temperature)
    (sums[i + 1] - sums[pmax(i - k, 0) + 1]) / pmin(i, k)
  }
  slow <- trailing(if (day == 24) 48 else 3)
  far <- h > 7 * day
  recent <- ifelse(far, normal[n + h], slow[n + h])
  cbind(temp = ifelse(far, normal[n + h], temperature[n + h]), slow = recent, change = recent - trailing(7 * day)[n])
}

# Whether the day is a bridge day, and whether the same weekday of the last known week was one.
bridge_rows <- function(cal, n, h) {
  week <- if (length(unique(cal$hour)) > 1) 168 else 7
  cbind(bridge = cal$bridge[n + h], was_bridge = cal$bridge[n + h - week * ceiling(h / week)])
}

# `temperature`, if given, covers the known past and the steps ahead (NA beyond the forecast).
# The live models also know bridge days; the 12-month benchmark was run without them.
fit_lightgbm <- function(d, steps, setting, temperature = NULL, bridge = FALSE) {
  hourly <- inherits(d$time, "POSIXct")
  y <- log(d$y); n <- length(y)
  cal <- calendar(c(d$time, ahead(d, steps)))
  from <- seq(n - steps, n - setting$window, by = if (hourly) -11 else -1)
  grid <- expand.grid(h = seq_len(steps), n = from)
  train <- tree_rows(y, cal, grid$n, grid$h)
  new <- tree_rows(y, cal, rep(n, steps), seq_len(steps))
  if (!is.null(temperature)) {
    stopifnot(length(temperature) == n + steps)
    train$x <- cbind(train$x, temperature_rows(temperature, cal, n, grid$n, grid$h))
    new$x <- cbind(new$x, temperature_rows(temperature, cal, n, rep(n, steps), seq_len(steps)))
  }
  if (bridge) {
    train$x <- cbind(train$x, bridge_rows(cal, grid$n, grid$h))
    new$x <- cbind(new$x, bridge_rows(cal, rep(n, steps), seq_len(steps)))
  }
  target <- y[grid$n + grid$h] - train$level
  why <- NULL
  bands <- sapply(Q, \(q) {
    data <- lightgbm::lgb.Dataset(train$x, label = target)
    fit <- lightgbm::lgb.train(
      list(objective = "quantile", alpha = q, learning_rate = 0.05, num_leaves = setting$leaves,
           min_data_in_leaf = setting$leaf_size, feature_fraction = 0.8, bagging_fraction = 0.7,
           bagging_freq = 1, num_threads = 1, seed = 1, deterministic = TRUE, verbose = -1),
      data, nrounds = setting$rounds
    )
    if (q == 0.5) why <<- tryCatch(explain_lightgbm(fit, new$x), error = \(e) NULL) # nice to have
    predict(fit, new$x)
  })
  p <- exp(new$level + t(apply(bands, 1, sort)))
  if (!is.null(why)) attr(p, "why") <- cbind(level = exp(new$level), why)
  p
}

# What moves the middle forecast away from the last week's mean, in log load. These are SHAP
# values, summed over related inputs. Together they give exactly the forecast.
reasons <- c(
  doy = "season", hour = "calendar", wday = "calendar", holiday = "calendar", yearend = "calendar",
  was_holiday = "calendar", bridge = "calendar", was_bridge = "calendar", temp = "temperature", slow = "temperature", change = "temperature"
)
explain_lightgbm <- function(fit, x) {
  parts <- predict(fit, x, type = "contrib") # one column per input, then the average forecast
  reason <- reasons[c(colnames(x), "average")]
  reason[is.na(reason)] <- "recent"
  t(rowsum(t(parts), unname(reason)))
}

# ---- settings ----
# Candidates per model. run.R picks one on the validation year; the test year is not used.
year_h <- 8760
settings <- list(
  hourly = list(
    naive = list(list()),
    ets = list(list(window = 24 * 7 * 6), list(window = 24 * 7 * 12)),
    arima = list(
      list(window = 24 * 7 * 8, k = c(1:6, 7 * 2:8), order = c(2, 0, 1), seasonal = c(1, 0, 0), method = "CSS"),
      list(window = 24 * 7 * 16, k = c(1:20, 7 * 3:8), order = c(2, 0, 1), seasonal = c(1, 0, 0), method = "CSS")
    ),
    gam = list(list(window = 2 * year_h, k = 12), list(window = 4 * year_h, k = 20)),
    lightgbm = list(
      list(window = 2 * year_h, leaves = 31, leaf_size = 200, rounds = 200),
      list(window = 4 * year_h, leaves = 63, leaf_size = 200, rounds = 200)
    )
  ),
  daily = list(
    naive = list(list()),
    ets = list(list(window = 365), list(window = 3 * 365)),
    arima = list(
      list(window = 4 * 365, k = 1:3, order = c(2, 0, 1), seasonal = c(1, 0, 0), method = "CSS-ML"),
      list(window = 4 * 365, k = 1:2, order = c(1, 1, 1), seasonal = c(1, 0, 0), method = "CSS-ML")
    ),
    gam = list(list(window = 4 * 365, k = 12), list(window = 8 * 365, k = 20)),
    lightgbm = list(
      list(window = 4 * 365, leaves = 15, leaf_size = 100, rounds = 200),
      list(window = 7 * 365, leaves = 31, leaf_size = 100, rounds = 200)
    )
  )
)

fitters <- list(naive = fit_naive, ets = fit_ets, arima = fit_arima, gam = fit_gam, lightgbm = fit_lightgbm)
