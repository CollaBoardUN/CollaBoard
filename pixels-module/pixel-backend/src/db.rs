use futures_util::TryStreamExt;
use mongodb::{
    bson::{doc, Document},
    error::{ErrorKind, WriteFailure},
    options::{
        Acknowledgment, ClientOptions, IndexOptions, ReadConcern, ReadPreference, ReturnDocument,
        SelectionCriteria, WriteConcern,
    },
    Client, Database, IndexModel,
};
use serde::Serialize;
use std::collections::BTreeMap;
use std::sync::{
    atomic::{AtomicBool, AtomicU64, Ordering},
    Arc, Mutex, MutexGuard,
};
use std::time::{Duration, SystemTime, UNIX_EPOCH};
use tokio::{
    sync::{mpsc, watch, OwnedSemaphorePermit, Semaphore},
    time::{self, Instant},
};
use tracing::{error, info};

use crate::{
    canvas::{hex_to_palette_index, AtomicCanvas, CANVAS_WIDTH, TOTAL_PIXELS},
    models::PixelRecord,
};

#[cfg(test)]
mod tests;
mod worker;

pub const MAX_PENDING: usize = 10_000;
const MAX_PENDING_USER_BYTES: usize = 16 * 1024 * 1024;
const OPERATION_TIMEOUT: Duration = Duration::from_millis(2500);
const PREPARE_TIMEOUT: Duration = Duration::from_secs(4);
const MAX_ADMISSION_AGE: Duration = Duration::from_secs(16);
pub const SHUTDOWN_TIMEOUT: Duration = Duration::from_secs(7);

#[derive(Clone)]
pub struct MongoPersistence {
    db: Option<Database>,
    shared: Arc<PersistenceState>,
}

struct PersistenceState {
    admission: Mutex<CanvasAdmission>,
    slots: Arc<Semaphore>,
    user_bytes: Arc<Semaphore>,
    connected: AtomicBool,
    counters: Counters,
    progress: Arc<Mutex<Progress>>,
}

struct Progress {
    pending: BTreeMap<i64, Instant>,
    disconnected_at: Option<Instant>,
}

struct PendingAge {
    progress: Arc<Mutex<Progress>>,
    sequence: i64,
}

impl Drop for PendingAge {
    fn drop(&mut self) {
        self.progress
            .lock()
            .expect("progreso R3")
            .pending
            .remove(&self.sequence);
    }
}

struct CanvasAdmission {
    open: bool,
    // Only kept until the first complete MongoDB snapshot is merged.
    touched: Option<Vec<bool>>,
}

#[derive(Default)]
struct Counters {
    admitted: AtomicU64,
    confirmed: AtomicU64,
    retries: AtomicU64,
    transient: AtomicU64,
    failed: AtomicU64,
    unknown: AtomicU64,
    rejected_full: AtomicU64,
    rejected_closed: AtomicU64,
    rejected_age: AtomicU64,
    first_attempts: AtomicU64,
    last_queue_wait_ms: AtomicU64,
    obsolete: AtomicU64,
    last_confirmed_unix_ms: AtomicU64,
    recovery_duration_ms: AtomicU64,
    flushes: AtomicU64,
    flush_total_ms: AtomicU64,
    last_flush_ms: AtomicU64,
}

#[derive(Serialize)]
pub(crate) struct PersistenceMetrics {
    pub(crate) pending: usize,
    pub(crate) oldest_pending_age_ms: u64,
    accepted: u64,
    first_attempts: u64,
    last_queue_wait_ms: u64,
    rejected_full: u64,
    rejected_age: u64,
    rejected_closed: u64,
    retries: u64,
    transient: u64,
    confirmed: u64,
    failed: u64,
    unknown: u64,
    obsolete: u64,
    expired_before_first_attempt: u64,
    last_confirmed_unix_ms: u64,
    recovery_duration_ms: u64,
    flushes: u64,
    flush_total_ms: u64,
    last_flush_ms: u64,
}

pub struct PendingPixel {
    record: PixelRecord,
    admitted_at: Instant,
    first_attempt_at: Option<Instant>,
    sequence: i64,
    attempts: u8,
    ambiguous: bool,
    _age: PendingAge,
    _slot: OwnedSemaphorePermit,
    _bytes: OwnedSemaphorePermit,
}

pub(crate) struct Admission<'a> {
    gate: MutexGuard<'a, CanvasAdmission>,
    channel: mpsc::Permit<'a, PendingPixel>,
    slot: OwnedSemaphorePermit,
    bytes: OwnedSemaphorePermit,
    admitted: &'a AtomicU64,
    progress: &'a Arc<Mutex<Progress>>,
}

impl Admission<'_> {
    pub(crate) fn commit(mut self, record: PixelRecord, index: usize) {
        let sequence = i64::try_from(self.admitted.fetch_add(1, Ordering::Relaxed) + 1)
            .expect("secuencia de Pixels agotada");
        let admitted_at = Instant::now();
        if let Some(touched) = &mut self.gate.touched {
            touched[index] = true;
        }
        self.progress
            .lock()
            .expect("progreso R3")
            .pending
            .insert(sequence, admitted_at);
        self.channel.send(PendingPixel {
            record,
            admitted_at,
            first_attempt_at: None,
            sequence,
            attempts: 0,
            ambiguous: false,
            _age: PendingAge {
                progress: self.progress.clone(),
                sequence,
            },
            _slot: self.slot,
            _bytes: self.bytes,
        });
    }
}

impl MongoPersistence {
    pub async fn new(uri: &str, db_name: &str) -> Self {
        // Construct the client without pinging. SDAM keeps this client alive
        // across startup outages and changes of PRIMARY.
        let db = match ClientOptions::parse(uri).await {
            Ok(mut options) => {
                options.connect_timeout = Some(Duration::from_secs(2));
                options.server_selection_timeout = Some(Duration::from_secs(2));
                options.selection_criteria =
                    Some(SelectionCriteria::ReadPreference(ReadPreference::Primary));
                options.retry_writes = Some(true);
                options.read_concern = Some(ReadConcern::majority());
                options.write_concern = Some(
                    WriteConcern::builder()
                        .w(Acknowledgment::Majority)
                        .journal(true)
                        .w_timeout(Duration::from_secs(2))
                        .build(),
                );
                match Client::with_options(options) {
                    Ok(client) => Some(client.database(db_name)),
                    Err(_) => {
                        error!(
                            reason = "invalid_mongo_options",
                            "Pixels: persistencia deshabilitada"
                        );
                        None
                    }
                }
            }
            Err(_) => {
                error!(
                    reason = "invalid_mongo_uri",
                    "Pixels: persistencia deshabilitada"
                );
                None
            }
        };
        Self::with_database(db, MAX_PENDING)
    }

    fn with_database(db: Option<Database>, limit: usize) -> Self {
        Self {
            shared: Arc::new(PersistenceState {
                admission: Mutex::new(CanvasAdmission {
                    open: db.is_some(),
                    touched: Some(vec![false; TOTAL_PIXELS]),
                }),
                slots: Arc::new(Semaphore::new(limit)),
                user_bytes: Arc::new(Semaphore::new(MAX_PENDING_USER_BYTES)),
                connected: AtomicBool::new(false),
                counters: Counters::default(),
                progress: Arc::new(Mutex::new(Progress {
                    pending: BTreeMap::new(),
                    disconnected_at: Some(Instant::now()),
                })),
            }),
            db,
        }
    }

    pub fn is_connected(&self) -> bool {
        self.shared.connected.load(Ordering::Relaxed)
    }

    pub(crate) fn persistence_state(&self) -> &'static str {
        if !self
            .shared
            .admission
            .lock()
            .expect("admisión de Pixels")
            .open
        {
            "blocked"
        } else if self.is_connected() {
            "ok"
        } else {
            "retrying"
        }
    }

    pub(crate) fn metrics(&self) -> PersistenceMetrics {
        let progress = self.shared.progress.lock().expect("progreso R3");
        let c = &self.shared.counters;
        let load = |counter: &AtomicU64| counter.load(Ordering::Relaxed);
        PersistenceMetrics {
            pending: progress.pending.len(),
            oldest_pending_age_ms: progress
                .pending
                .first_key_value()
                .map_or(0, |(_, admitted)| admitted.elapsed().as_millis() as u64),
            accepted: load(&c.admitted),
            first_attempts: load(&c.first_attempts),
            last_queue_wait_ms: load(&c.last_queue_wait_ms),
            rejected_full: load(&c.rejected_full),
            rejected_age: load(&c.rejected_age),
            rejected_closed: load(&c.rejected_closed),
            retries: load(&c.retries),
            transient: load(&c.transient),
            confirmed: load(&c.confirmed),
            failed: load(&c.failed),
            unknown: load(&c.unknown),
            obsolete: load(&c.obsolete),
            // Queue age can reject a new event. It never expires an admitted event.
            expired_before_first_attempt: 0,
            last_confirmed_unix_ms: load(&c.last_confirmed_unix_ms),
            recovery_duration_ms: load(&c.recovery_duration_ms),
            flushes: load(&c.flushes),
            flush_total_ms: load(&c.flush_total_ms),
            last_flush_ms: load(&c.last_flush_ms),
        }
    }

    pub(crate) fn reserve<'a>(
        &'a self,
        tx: &'a mpsc::Sender<PendingPixel>,
        user_bytes: usize,
    ) -> Option<Admission<'a>> {
        let counters = &self.shared.counters;
        let gate = self.shared.admission.lock().expect("admisión de Pixels");
        if !gate.open || tx.is_closed() {
            counters.rejected_closed.fetch_add(1, Ordering::Relaxed);
            return None;
        }
        if self
            .shared
            .progress
            .lock()
            .expect("progreso R3")
            .pending
            .first_key_value()
            .is_some_and(|(_, admitted)| admitted.elapsed() >= MAX_ADMISSION_AGE)
        {
            counters.rejected_age.fetch_add(1, Ordering::Relaxed);
            return None;
        }
        let channel = match tx.try_reserve() {
            Ok(permit) => permit,
            Err(mpsc::error::TrySendError::Full(_)) => {
                counters.rejected_full.fetch_add(1, Ordering::Relaxed);
                return None;
            }
            Err(mpsc::error::TrySendError::Closed(_)) => {
                counters.rejected_closed.fetch_add(1, Ordering::Relaxed);
                return None;
            }
        };
        let Ok(slot) = self.shared.slots.clone().try_acquire_owned() else {
            counters.rejected_full.fetch_add(1, Ordering::Relaxed);
            return None;
        };
        let bytes = u32::try_from(user_bytes).ok().and_then(|bytes| {
            self.shared
                .user_bytes
                .clone()
                .try_acquire_many_owned(bytes)
                .ok()
        });
        let Some(bytes) = bytes else {
            counters.rejected_full.fetch_add(1, Ordering::Relaxed);
            return None;
        };
        Some(Admission {
            gate,
            channel,
            slot,
            bytes,
            admitted: &counters.admitted,
            progress: &self.shared.progress,
        })
    }

    fn close_admission(&self) {
        self.shared
            .admission
            .lock()
            .expect("admisión de Pixels")
            .open = false;
    }

    fn observe_connection(&self, connected: bool, reason: &'static str) {
        if self.shared.connected.swap(connected, Ordering::Relaxed) != connected {
            let mut progress = self.shared.progress.lock().expect("progreso R3");
            if connected {
                if let Some(started) = progress.disconnected_at.take() {
                    self.shared
                        .counters
                        .recovery_duration_ms
                        .store(started.elapsed().as_millis() as u64, Ordering::Relaxed);
                }
            } else {
                progress.disconnected_at = Some(Instant::now());
            }
            info!(connected, reason, "Pixels: conectividad MongoDB");
        }
    }

    pub async fn start_batch_worker(
        self,
        canvas: Arc<AtomicCanvas>,
        rx: mpsc::Receiver<PendingPixel>,
        shutdown: watch::Receiver<bool>,
    ) -> tokio::task::JoinHandle<()> {
        worker::start(self, canvas, rx, shutdown).await
    }

    async fn prepare(&self, canvas: &AtomicCanvas) -> Result<i64, OperationError> {
        let db = self
            .db
            .as_ref()
            .ok_or(OperationError::Configuration("invalid_mongo_configuration"))?;
        let initialize = async {
            let pixels = db.collection::<Document>("pixels");
            let index = IndexModel::builder()
                .keys(doc! {"x": 1, "y": 1})
                .options(
                    IndexOptions::builder()
                        .unique(true)
                        .name("r3_pixel_coordinate".to_string())
                        .build(),
                )
                .build();
            pixels
                .create_index(index)
                .await
                .map_err(|e| classify(&e, false, true))?;

            let counter = db.collection::<Document>("r3_persistence");
            let writer = counter
                .find_one_and_update(
                    doc! {"_id": "pixel_writer"},
                    doc! {"$inc": {"epoch": 1_i64}},
                )
                .return_document(ReturnDocument::After)
                .upsert(true)
                .await
                .map_err(|e| classify(&e, false, true))?;
            let epoch = writer
                .and_then(|entry| entry.get_i64("epoch").ok())
                .filter(|value| *value > 0)
                .ok_or(OperationError::Configuration("invalid_writer_epoch"))?;

            let mut cursor = pixels
                .find(doc! {})
                .projection(doc! {"x": 1, "y": 1, "color": 1})
                .await
                .map_err(|e| classify(&e, false, true))?;
            let mut snapshot = vec![u8::MAX; TOTAL_PIXELS];
            while let Some(pixel) = cursor
                .try_next()
                .await
                .map_err(|e| classify(&e, false, true))?
            {
                if let (Some(x), Some(y), Ok(color)) = (
                    pixel_coordinate(&pixel, "x"),
                    pixel_coordinate(&pixel, "y"),
                    pixel.get_str("color"),
                ) {
                    if let Some(index) = AtomicCanvas::coords_to_index(x, y) {
                        snapshot[index] = hex_to_palette_index(color);
                    }
                }
            }
            self.merge_snapshot(canvas, &snapshot);
            Ok(epoch)
        };
        time::timeout(PREPARE_TIMEOUT, initialize)
            .await
            .unwrap_or(Err(OperationError::Retry {
                reason: "initialize_timeout",
                ambiguous: false,
                disconnected: true,
            }))
    }

    fn merge_snapshot(&self, canvas: &AtomicCanvas, snapshot: &[u8]) {
        let mut gate = self.shared.admission.lock().expect("admisión de Pixels");
        if let Some(touched) = gate.touched.take() {
            let mut restored = 0;
            for (index, (&color, touched)) in snapshot.iter().zip(touched).enumerate() {
                if !touched && color != u8::MAX {
                    let _ = canvas.set_pixel(index % CANVAS_WIDTH, index / CANVAS_WIDTH, color);
                    restored += 1;
                }
            }
            info!(
                restored,
                "Pixels: snapshot persistido integrado en el lienzo"
            );
        }
    }

    async fn probe(&self) -> Result<(), OperationError> {
        let db = self
            .db
            .as_ref()
            .ok_or(OperationError::Configuration("invalid_mongo_configuration"))?;
        let ping = async {
            db.run_command(doc! {"ping": 1})
                .await
                .map_err(|e| classify(&e, false, true))?;
            Ok(())
        };
        time::timeout(OPERATION_TIMEOUT, ping)
            .await
            .unwrap_or(Err(OperationError::Retry {
                reason: "probe_timeout",
                ambiguous: false,
                disconnected: true,
            }))
    }

    async fn write(
        &self,
        event: &PendingPixel,
        epoch: i64,
        budget: Duration,
    ) -> Result<(), OperationError> {
        let db = self
            .db
            .as_ref()
            .ok_or(OperationError::Configuration("invalid_mongo_configuration"))?;
        let collection = db.collection::<Document>("pixels");
        let filter = doc! {"x": event.record.x as i64, "y": event.record.y as i64};
        let operation = async {
            let result = collection
                .update_one(
                    filter.clone(),
                    ordered_update(&event.record, epoch, event.sequence),
                )
                .upsert(true)
                .await
                .map_err(|e| classify(&e, true, false))?;
            if result.modified_count > 0 || result.upserted_id.is_some() {
                return Ok(());
            }
            // A no-op may be a retry of an already applied write or an older
            // version. Only an exact majority read can confirm the former.
            let stored_version = collection
                .find_one(filter)
                .projection(doc! {"_id": 0, "r3Epoch": 1, "r3Sequence": 1})
                .await
                .map_err(|e| classify(&e, false, false).after_unverified_write())?
                .and_then(|doc| {
                    Some((
                        doc.get_i64("r3Epoch").ok()?,
                        doc.get_i64("r3Sequence").ok()?,
                    ))
                });
            let version = (epoch, event.sequence);
            match stored_version {
                Some(stored) if stored == version => Ok(()),
                Some(stored) if stored > version => Err(OperationError::Obsolete),
                _ => Err(OperationError::Retry {
                    reason: "version_not_confirmed",
                    ambiguous: true,
                    disconnected: false,
                }),
            }
        };
        time::timeout(budget.min(OPERATION_TIMEOUT), operation)
            .await
            .unwrap_or(Err(OperationError::Retry {
                reason: "write_deadline",
                ambiguous: true,
                disconnected: true,
            }))
    }
}

fn pixel_coordinate(pixel: &Document, name: &str) -> Option<usize> {
    let value = pixel
        .get_i64(name)
        .ok()
        .or_else(|| pixel.get_i32(name).ok().map(i64::from))?;
    usize::try_from(value).ok()
}

fn ordered_update(record: &PixelRecord, epoch: i64, sequence: i64) -> Vec<Document> {
    let fields = doc! {
        "color": &record.color,
        "author": &record.user_id,
        "updatedAt": &record.timestamp,
        "r3Epoch": epoch,
        "r3Sequence": sequence,
    };
    vec![doc! {"$replaceWith": {"$cond": [
        {"$or": [
            {"$lt": [{"$ifNull": ["$r3Epoch", 0_i64]}, epoch]},
            {"$and": [
                {"$eq": ["$r3Epoch", epoch]},
                {"$lt": ["$r3Sequence", sequence]},
            ]},
        ]},
        {"$mergeObjects": ["$$ROOT", {"$literal": fields}]},
        "$$ROOT",
    ]}}]
}

#[derive(Clone, Copy, Debug)]
enum OperationError {
    Retry {
        reason: &'static str,
        ambiguous: bool,
        disconnected: bool,
    },
    Configuration(&'static str),
    ConfigurationAfterWrite(&'static str),
    Rejected(&'static str),
    Obsolete,
}

impl OperationError {
    fn after_unverified_write(self) -> Self {
        match self {
            Self::Retry {
                reason,
                disconnected,
                ..
            } => Self::Retry {
                reason,
                ambiguous: true,
                disconnected,
            },
            Self::Configuration(reason) | Self::ConfigurationAfterWrite(reason) => {
                Self::ConfigurationAfterWrite(reason)
            }
            Self::Rejected(_) | Self::Obsolete => Self::Retry {
                reason: "reconcile_failed",
                ambiguous: true,
                disconnected: false,
            },
        }
    }
}

fn classify(error: &mongodb::error::Error, writing: bool, initializing: bool) -> OperationError {
    let ambiguous = writing && !error.contains_label("NoWritesPerformed");
    let retry = |reason, ambiguous, disconnected| OperationError::Retry {
        reason,
        ambiguous,
        disconnected,
    };
    let code = match error.kind.as_ref() {
        ErrorKind::Authentication { .. } => return OperationError::Configuration("authentication"),
        ErrorKind::InvalidArgument { .. } => {
            return OperationError::Configuration("invalid_mongo_configuration")
        }
        ErrorKind::ServerSelection { .. } => return retry("server_selection", false, true),
        ErrorKind::Io(_) | ErrorKind::ConnectionPoolCleared { .. } => {
            return retry("connection", ambiguous, true)
        }
        ErrorKind::Command(command) => command.code,
        ErrorKind::Write(WriteFailure::WriteError(write)) => write.code,
        ErrorKind::Write(WriteFailure::WriteConcernError(_)) => {
            return retry("write_concern", ambiguous, true)
        }
        _ => 0,
    };
    classify_code(
        code,
        writing,
        initializing,
        ambiguous,
        error.contains_label("RetryableWriteError"),
        matches!(
            error.kind.as_ref(),
            ErrorKind::Command(_) | ErrorKind::Write(WriteFailure::WriteError(_))
        ),
    )
}

fn classify_code(
    code: i32,
    writing: bool,
    initializing: bool,
    ambiguous: bool,
    retryable: bool,
    rejected: bool,
) -> OperationError {
    let retry = |reason, ambiguous, disconnected| OperationError::Retry {
        reason,
        ambiguous,
        disconnected,
    };
    match code {
        13 | 18 => OperationError::Configuration("authentication_or_authorization"),
        91 | 189 | 10107 | 11600 | 11602 | 13435 | 13436 => {
            retry("election_or_stepdown", ambiguous, true)
        }
        6 | 7 | 89 | 262 => retry("transient_network", ambiguous, true),
        11000 if writing => retry("concurrent_coordinate_upsert", false, false),
        _ if retryable => retry("retryable_write", ambiguous, true),
        _ if initializing => retry("prepare_command", false, true),
        _ if rejected => OperationError::Rejected("write_rejected"),
        _ => retry("unclassified_mongo_result", ambiguous, true),
    }
}
