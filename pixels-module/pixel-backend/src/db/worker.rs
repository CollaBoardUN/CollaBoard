use super::*;
use std::collections::VecDeque;
use tracing::warn;

const BATCH_SIZE: usize = 100;
const FLUSH_INTERVAL: Duration = Duration::from_secs(2);
const HEALTH_INTERVAL: Duration = Duration::from_secs(2);
const EVENT_BUDGET: Duration = Duration::from_secs(20);
const MAX_ATTEMPTS: u8 = 5;
const MAX_BACKOFF: Duration = Duration::from_secs(2);
const PREPARE_CONFLICT_BACKOFF: Duration = Duration::from_secs(5);

pub(super) async fn start(
    mongo: MongoPersistence,
    canvas: Arc<AtomicCanvas>,
    rx: mpsc::Receiver<PendingPixel>,
    mut shutdown: watch::Receiver<bool>,
) -> tokio::task::JoinHandle<()> {
    let mut worker = Worker {
        permanently_blocked: mongo.db.is_none(),
        mongo,
        canvas,
        rx,
        batch: VecDeque::with_capacity(BATCH_SIZE),
        epoch: None,
        flushing_since: None,
        next_attempt: Instant::now(),
        next_probe: Instant::now(),
        consecutive_failures: 0,
        closing: false,
        last_report: Instant::now(),
        flushes: 0,
        flush_total_ms: 0,
    };
    // Preserve the normal startup snapshot, while allowing a bounded offline start.
    if !worker.permanently_blocked {
        worker.refresh().await;
    }
    tokio::spawn(async move {
        if !*shutdown.borrow() {
            tokio::select! {
                _ = worker.run() => {},
                _ = shutdown.changed() => {},
            }
        }
        worker.mongo.close_admission();
        worker.rx.close();
        worker.closing = true;
        if time::timeout(SHUTDOWN_TIMEOUT, worker.run()).await.is_err() {
            worker.abandon();
        }
        worker.mongo.observe_connection(false, "worker_stopped");
        worker.report("shutdown", Duration::ZERO);
    })
}

struct Worker {
    mongo: MongoPersistence,
    canvas: Arc<AtomicCanvas>,
    rx: mpsc::Receiver<PendingPixel>,
    batch: VecDeque<PendingPixel>,
    epoch: Option<i64>,
    flushing_since: Option<Instant>,
    next_attempt: Instant,
    next_probe: Instant,
    consecutive_failures: u8,
    permanently_blocked: bool,
    closing: bool,
    last_report: Instant,
    flushes: u64,
    flush_total_ms: u64,
}

impl Worker {
    async fn run(&mut self) {
        let mut ticker = time::interval_at(Instant::now() + FLUSH_INTERVAL, FLUSH_INTERVAL);
        ticker.set_missed_tick_behavior(time::MissedTickBehavior::Skip);
        loop {
            if self.closing && self.flushing_since.is_none() {
                while self.batch.len() < BATCH_SIZE {
                    match self.rx.try_recv() {
                        Ok(event) => self.batch.push_back(event),
                        Err(_) => break,
                    }
                }
                if self.batch.is_empty() {
                    return;
                }
                self.flushing_since = Some(Instant::now());
            }
            if let Some(started) = self.flushing_since {
                if self.batch.is_empty() {
                    self.flushing_since = None;
                    self.flushes += 1;
                    let elapsed = started.elapsed();
                    let elapsed_ms = elapsed.as_millis() as u64;
                    self.flush_total_ms += elapsed_ms;
                    let counters = &self.mongo.shared.counters;
                    counters.last_flush_ms.store(elapsed_ms, Ordering::Relaxed);
                    counters.flushes.store(self.flushes, Ordering::Relaxed);
                    counters
                        .flush_total_ms
                        .store(self.flush_total_ms, Ordering::Relaxed);
                    self.report("flush", elapsed);
                } else {
                    self.flush_head().await;
                }
                continue;
            }

            tokio::select! {
                event = self.rx.recv() => {
                    if let Some(event) = event {
                        self.batch.push_back(event);
                        if self.batch.len() == BATCH_SIZE {
                            self.flushing_since = Some(Instant::now());
                        }
                    } else {
                        self.closing = true;
                    }
                }
                _ = ticker.tick() => {
                    if !self.batch.is_empty() {
                        self.flushing_since = Some(Instant::now());
                    } else {
                        self.report("idle", Duration::ZERO);
                    }
                }
                _ = time::sleep_until(self.next_probe), if !self.permanently_blocked => self.refresh().await,
            }
        }
    }

    async fn flush_head(&mut self) {
        let head = self.batch.front().expect("lote pendiente");
        let now = Instant::now();
        let deadline = head.first_attempt_at.map(|start| start + EVENT_BUDGET);
        if self.permanently_blocked
            || deadline.is_some_and(|expiry| now >= expiry)
            || head.attempts >= MAX_ATTEMPTS
        {
            let terminal = if head.ambiguous {
                Terminal::Unknown
            } else {
                Terminal::Failed
            };
            self.finish_head(terminal);
            return;
        }
        if now < self.next_attempt {
            time::sleep_until(
                deadline.map_or(self.next_attempt, |expiry| expiry.min(self.next_attempt)),
            )
            .await;
            return;
        }
        let Some(epoch) = self.epoch else {
            self.refresh().await;
            return;
        };

        let event = self.batch.front_mut().expect("lote pendiente");
        let previous_ambiguity = event.ambiguous;
        let remaining = begin_attempt(event, &self.mongo.shared.counters, now);
        // On cancellation (SIGTERM), the operation may already be in MongoDB.
        event.ambiguous = true;
        let result = self.mongo.write(event, epoch, remaining).await;
        event.ambiguous = previous_ambiguity;
        match result {
            Ok(()) => {
                self.mongo.observe_connection(true, "majority_confirmed");
                self.recovered();
                self.finish_head(Terminal::Confirmed);
            }
            Err(OperationError::Retry {
                reason,
                ambiguous,
                disconnected,
            }) => {
                event.ambiguous |= ambiguous;
                self.retry_later(reason, disconnected);
            }
            Err(OperationError::Configuration(reason)) => {
                self.block_permanently(reason);
            }
            Err(OperationError::ConfigurationAfterWrite(reason)) => {
                self.finish_head(Terminal::Unknown);
                self.block_permanently(reason);
            }
            Err(OperationError::Obsolete) => {
                self.mongo
                    .observe_connection(true, "majority_newer_version");
                self.recovered();
                self.mongo
                    .shared
                    .counters
                    .obsolete
                    .fetch_add(1, Ordering::Relaxed);
                self.finish_head(Terminal::Unknown);
            }
            Err(OperationError::Rejected(reason)) => {
                let terminal = if event.ambiguous {
                    Terminal::Unknown
                } else {
                    Terminal::Failed
                };
                warn!(reason, "Pixels: operación rechazada por MongoDB");
                self.finish_head(terminal);
            }
        }
    }

    async fn refresh(&mut self) {
        let result = if self.epoch.is_none() {
            self.mongo.prepare(&self.canvas).await.map(Some)
        } else {
            self.mongo.probe().await.map(|()| None)
        };
        match result {
            Ok(epoch) => {
                if let Some(epoch) = epoch {
                    self.epoch = Some(epoch);
                }
                self.mongo.observe_connection(true, "primary_reachable");
                self.recovered();
            }
            Err(OperationError::Retry {
                reason,
                disconnected,
                ..
            }) => {
                self.retry_later(reason, disconnected);
                if reason == "prepare_command" {
                    self.next_attempt = Instant::now() + PREPARE_CONFLICT_BACKOFF;
                    self.next_probe = self.next_attempt;
                }
            }
            Err(
                OperationError::Configuration(reason)
                | OperationError::ConfigurationAfterWrite(reason)
                | OperationError::Rejected(reason),
            ) => self.block_permanently(reason),
            Err(OperationError::Obsolete) => unreachable!("preparación sin escritura de píxel"),
        }
    }

    fn retry_later(&mut self, reason: &'static str, disconnected: bool) {
        self.mongo
            .shared
            .counters
            .transient
            .fetch_add(1, Ordering::Relaxed);
        if disconnected {
            self.mongo.observe_connection(false, reason);
        }
        if self.consecutive_failures == 0 {
            warn!(reason, "Pixels: reintento de persistencia");
        }
        self.next_attempt = Instant::now() + backoff(self.consecutive_failures);
        self.next_probe = self.next_attempt;
        self.consecutive_failures = self.consecutive_failures.saturating_add(1);
    }

    fn recovered(&mut self) {
        self.consecutive_failures = 0;
        self.next_attempt = Instant::now();
        self.next_probe = self.next_attempt + HEALTH_INTERVAL;
    }

    fn block_permanently(&mut self, reason: &'static str) {
        self.permanently_blocked = true;
        self.mongo.close_admission();
        self.mongo.observe_connection(false, reason);
        error!(
            reason,
            "Pixels: persistencia bloqueada por un error permanente"
        );
    }

    fn finish_head(&mut self, terminal: Terminal) {
        terminal.count(&self.mongo.shared.counters);
        self.batch.pop_front().expect("lote pendiente");
    }

    fn abandon(&mut self) {
        while let Some(event) = self.batch.pop_front() {
            let terminal = if event.ambiguous {
                Terminal::Unknown
            } else {
                Terminal::Failed
            };
            terminal.count(&self.mongo.shared.counters);
        }
        while self.rx.try_recv().is_ok() {
            Terminal::Failed.count(&self.mongo.shared.counters);
        }
        warn!("Pixels: agotado el plazo de drenaje; los eventos restantes se contabilizaron");
    }

    fn report(&mut self, phase: &'static str, elapsed: Duration) {
        if phase != "shutdown" && self.last_report.elapsed() < FLUSH_INTERVAL {
            return;
        }
        self.last_report = Instant::now();
        let stats = &self.mongo.shared.counters;
        let metrics = self.mongo.metrics();
        info!(
            phase,
            accepted = stats.admitted.load(Ordering::Relaxed),
            pending = metrics.pending,
            oldest_pending_age_ms = metrics.oldest_pending_age_ms,
            queued = self.rx.len(),
            in_batch = self.batch.len(),
            confirmed = stats.confirmed.load(Ordering::Relaxed),
            retries = stats.retries.load(Ordering::Relaxed),
            transient = stats.transient.load(Ordering::Relaxed),
            failed = stats.failed.load(Ordering::Relaxed),
            unknown = stats.unknown.load(Ordering::Relaxed),
            rejected_full = stats.rejected_full.load(Ordering::Relaxed),
            rejected_closed = stats.rejected_closed.load(Ordering::Relaxed),
            rejected_age = stats.rejected_age.load(Ordering::Relaxed),
            first_attempts = stats.first_attempts.load(Ordering::Relaxed),
            obsolete = stats.obsolete.load(Ordering::Relaxed),
            flush_ms = elapsed.as_millis() as u64,
            flushes = self.flushes,
            flush_total_ms = self.flush_total_ms,
            "Pixels: resumen de persistencia R3",
        );
    }
}

#[derive(Clone, Copy)]
enum Terminal {
    Confirmed,
    Failed,
    Unknown,
}

impl Terminal {
    fn count(self, stats: &Counters) {
        match self {
            Self::Confirmed => {
                let now = SystemTime::now()
                    .duration_since(UNIX_EPOCH)
                    .unwrap_or_default();
                stats
                    .last_confirmed_unix_ms
                    .store(now.as_millis() as u64, Ordering::Relaxed);
                &stats.confirmed
            }
            Self::Failed => &stats.failed,
            Self::Unknown => &stats.unknown,
        }
        .fetch_add(1, Ordering::Relaxed);
    }
}

fn begin_attempt(event: &mut PendingPixel, counters: &Counters, now: Instant) -> Duration {
    if event.attempts == 0 {
        event.first_attempt_at = Some(now);
        counters.first_attempts.fetch_add(1, Ordering::Relaxed);
        counters.last_queue_wait_ms.store(
            now.saturating_duration_since(event.admitted_at).as_millis() as u64,
            Ordering::Relaxed,
        );
    } else {
        counters.retries.fetch_add(1, Ordering::Relaxed);
    }
    event.attempts += 1;
    (event.first_attempt_at.expect("primer intento") + EVENT_BUDGET).saturating_duration_since(now)
}

fn backoff(failures: u8) -> Duration {
    Duration::from_millis(150 * (1_u64 << failures.min(4))).min(MAX_BACKOFF)
}

#[cfg(test)]
mod tests {
    use super::*;

    async fn queued_worker() -> (Worker, mpsc::Sender<PendingPixel>) {
        let mongo = MongoPersistence::new("mongodb://127.0.0.1:1", "collaboard_pixels").await;
        let (tx, rx) = mpsc::channel(4);
        for index in 0..4 {
            let record = PixelRecord {
                x: index,
                y: 0,
                color: "#FFFFFF".into(),
                user_id: "fixture".into(),
                timestamp: String::new(),
            };
            mongo
                .reserve(&tx, record.user_id.len())
                .unwrap()
                .commit(record, index);
        }
        let now = Instant::now();
        (
            Worker {
                mongo,
                canvas: Arc::new(AtomicCanvas::new()),
                rx,
                batch: VecDeque::new(),
                epoch: Some(1),
                flushing_since: None,
                next_attempt: now,
                next_probe: now,
                consecutive_failures: 0,
                permanently_blocked: false,
                closing: false,
                last_report: now,
                flushes: 0,
                flush_total_ms: 0,
            },
            tx,
        )
    }

    #[tokio::test]
    async fn partial_batch_keeps_confirmed_head_and_classifies_exhaustion() {
        let (mut worker, _tx) = queued_worker().await;
        while let Ok(event) = worker.rx.try_recv() {
            worker.batch.push_back(event);
        }
        worker.finish_head(Terminal::Confirmed);
        let ambiguous = worker.batch.front_mut().unwrap();
        ambiguous.ambiguous = true;
        ambiguous.attempts = MAX_ATTEMPTS;
        worker.flush_head().await;
        let expired = worker.batch.front_mut().unwrap();
        expired.first_attempt_at = Some(Instant::now() - EVENT_BUDGET);
        expired.attempts = 1;
        worker.flush_head().await;

        let stats = &worker.mongo.shared.counters;
        assert_eq!(stats.confirmed.load(Ordering::Relaxed), 1);
        assert_eq!(stats.unknown.load(Ordering::Relaxed), 1);
        assert_eq!(stats.failed.load(Ordering::Relaxed), 1);
        assert_eq!(worker.batch.front().unwrap().sequence, 4);
    }

    #[tokio::test]
    async fn queue_wait_over_twenty_seconds_does_not_consume_write_budget() {
        let (mut worker, _tx) = queued_worker().await;
        let mut event = worker.rx.try_recv().unwrap();
        event.admitted_at = Instant::now() - Duration::from_secs(25);
        let now = Instant::now();
        let c = &worker.mongo.shared.counters;
        assert_eq!(event.first_attempt_at, None);
        assert_eq!(begin_attempt(&mut event, c, now), EVENT_BUDGET);
        assert_eq!(
            begin_attempt(&mut event, c, now + Duration::from_secs(3)),
            Duration::from_secs(17)
        );
        assert_eq!(c.first_attempts.load(Ordering::Relaxed), 1);
        assert_eq!(c.retries.load(Ordering::Relaxed), 1);
        assert!(c.last_queue_wait_ms.load(Ordering::Relaxed) >= 25_000);
    }

    #[tokio::test]
    async fn aged_head_is_really_attempted_and_retained_on_connection_loss() {
        let (mut worker, _tx) = queued_worker().await;
        let mut head = worker.rx.try_recv().unwrap();
        head.admitted_at = Instant::now() - Duration::from_secs(25);
        worker.batch.push_back(head);
        worker.flush_head().await;
        let head = worker.batch.front().unwrap();
        assert_eq!(head.attempts, 1);
        assert!(head.first_attempt_at.is_some());
        let c = &worker.mongo.shared.counters;
        assert_eq!(c.failed.load(Ordering::Relaxed), 0);
        assert_eq!(c.transient.load(Ordering::Relaxed), 1);
    }

    #[tokio::test]
    async fn shutdown_counts_in_flight_unknown_and_never_sent_failed() {
        let (mut worker, _tx) = queued_worker().await;
        let mut in_flight = worker.rx.try_recv().unwrap();
        in_flight.ambiguous = true;
        worker.batch.push_back(in_flight);
        worker.mongo.close_admission();
        worker.rx.close();
        worker.abandon();
        let stats = &worker.mongo.shared.counters;
        assert_eq!(stats.unknown.load(Ordering::Relaxed), 1);
        assert_eq!(stats.failed.load(Ordering::Relaxed), 3);
        assert_eq!(stats.confirmed.load(Ordering::Relaxed), 0);
        assert_eq!(worker.mongo.shared.slots.available_permits(), MAX_PENDING);
    }

    #[test]
    fn retry_and_batch_parameters_are_bounded() {
        assert_eq!(BATCH_SIZE, 100);
        assert_eq!(FLUSH_INTERVAL, Duration::from_secs(2));
        assert_eq!(backoff(0), Duration::from_millis(150));
        assert_eq!(backoff(3), Duration::from_millis(1200));
        assert_eq!(backoff(u8::MAX), MAX_BACKOFF);
    }
}
