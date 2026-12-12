use dashmap::DashSet;
use std::collections::VecDeque;
use std::sync::atomic::{AtomicUsize, Ordering};
use std::sync::{Arc, Mutex};
use std::time::Duration;
use tokio::sync::{broadcast, mpsc, RwLock};

use crate::canvas::{palette_index_to_hex, AtomicCanvas, CANVAS_HEIGHT, CANVAS_WIDTH};
use crate::config::AppConfig;
use crate::cooldown::CooldownManager;
use crate::db::{MongoPersistence, PendingPixel};
use crate::models::{ActivityItem, PixelPoint, PixelRecord, ServerWsMessage};

#[derive(Clone)]
pub struct AppState {
    pub canvas: Arc<AtomicCanvas>,
    pub cooldown: Arc<CooldownManager>,
    pub broadcast_tx: broadcast::Sender<ServerWsMessage>,
    pub broadcast_raw_tx: broadcast::Sender<Arc<str>>,
    pub pending_batch: Arc<Mutex<Vec<PixelPoint>>>,
    persistence_tx: mpsc::Sender<PendingPixel>,
    pub total_placed: Arc<AtomicUsize>,
    pub unique_contributors: Arc<DashSet<String>>,
    pub users_online: Arc<AtomicUsize>,
    pub activities: Arc<RwLock<VecDeque<ActivityItem>>>,
    pub mongo: MongoPersistence,
    pub config: AppConfig,
}

#[derive(Debug)]
pub enum PlaceError {
    InvalidCoordinates,
    Cooldown(f64),
    PersistenceUnavailable,
}

impl std::fmt::Display for PlaceError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            Self::InvalidCoordinates => {
                f.write_str("Coordenadas fuera de los límites del lienzo (200x200)")
            }
            Self::Cooldown(remaining) => write!(
                f,
                "Debes esperar {remaining:.1} segundos antes de colocar otro píxel"
            ),
            Self::PersistenceUnavailable => {
                f.write_str("Persistencia sin capacidad para admitir el píxel")
            }
        }
    }
}

impl AppState {
    pub fn new(
        config: AppConfig,
        mongo: MongoPersistence,
        persistence_tx: mpsc::Sender<PendingPixel>,
    ) -> Self {
        let (broadcast_tx, _) = broadcast::channel(4096);
        let (broadcast_raw_tx, _) = broadcast::channel(4096);
        Self {
            canvas: Arc::new(AtomicCanvas::new()),
            cooldown: Arc::new(CooldownManager::new(config.cooldown_seconds)),
            broadcast_tx,
            broadcast_raw_tx,
            pending_batch: Arc::new(Mutex::new(Vec::with_capacity(256))),
            persistence_tx,
            total_placed: Arc::new(AtomicUsize::new(0)),
            unique_contributors: Arc::new(DashSet::new()),
            users_online: Arc::new(AtomicUsize::new(0)),
            activities: Arc::new(RwLock::new(VecDeque::with_capacity(32))),
            mongo,
            config,
        }
    }

    pub async fn apply_pixel(
        &self,
        x: usize,
        y: usize,
        color_hex: &str,
        user_id: &str,
    ) -> Result<PixelPoint, PlaceError> {
        let index = AtomicCanvas::coords_to_index(x, y).ok_or(PlaceError::InvalidCoordinates)?;
        let p_index = crate::canvas::hex_to_palette_index(color_hex);
        let canonical_color = palette_index_to_hex(p_index).to_string();
        let pixel_point = PixelPoint {
            x,
            y,
            color: canonical_color.clone(),
        };

        let activity = {
            // Reservation, canvas and WS publication follow the same order as
            // the FIFO. The reservation holds no lock across an await.
            let admission = self
                .mongo
                .reserve(&self.persistence_tx, user_id.len())
                .ok_or(PlaceError::PersistenceUnavailable)?;
            self.cooldown
                .check_and_update(user_id)
                .map_err(PlaceError::Cooldown)?;
            self.canvas
                .set_pixel(x, y, p_index)
                .map_err(|_| PlaceError::InvalidCoordinates)?;
            self.total_placed.fetch_add(1, Ordering::Relaxed);
            self.unique_contributors.insert(user_id.to_string());

            let timestamp = chrono::Utc::now().to_rfc3339();
            if self.config.batch_interval_ms > 0 {
                if let Ok(mut buf) = self.pending_batch.lock() {
                    buf.push(pixel_point.clone());
                }
            } else {
                let update_msg = ServerWsMessage::PixelUpdated {
                    pixels: vec![pixel_point.clone()],
                    user_id: user_id.to_string(),
                    timestamp: timestamp.clone(),
                };
                let _ = self.broadcast_tx.send(update_msg);
                let stats_msg = ServerWsMessage::StatsUpdated {
                    users_online: self.users_online.load(Ordering::Relaxed),
                    total_placed: self.total_placed.load(Ordering::Relaxed),
                    unique_contributors: self.unique_contributors.len(),
                };
                let _ = self.broadcast_tx.send(stats_msg);
            }
            let activity = ActivityItem {
                id: format!("{}_{}", chrono::Utc::now().timestamp_millis(), x * 1000 + y),
                x,
                y,
                color: canonical_color.clone(),
                user_id: user_id.to_string(),
                timestamp: timestamp.clone(),
            };
            admission.commit(
                PixelRecord {
                    x,
                    y,
                    color: canonical_color,
                    user_id: user_id.to_string(),
                    timestamp,
                },
                index,
            );
            activity
        };

        let mut acts = self.activities.write().await;
        acts.push_front(activity);
        if acts.len() > 15 {
            acts.pop_back();
        }
        Ok(pixel_point)
    }

    pub fn start_batch_broadcaster(&self) -> tokio::task::JoinHandle<()> {
        let interval_ms = self.config.batch_interval_ms.max(10);
        let state = self.clone();
        tokio::spawn(async move {
            let mut ticker = tokio::time::interval(Duration::from_millis(interval_ms));
            ticker.set_missed_tick_behavior(tokio::time::MissedTickBehavior::Skip);
            loop {
                ticker.tick().await;
                let pixels = {
                    let mut buf = match state.pending_batch.lock() {
                        Ok(g) => g,
                        Err(_) => continue,
                    };
                    if buf.is_empty() {
                        continue;
                    }
                    std::mem::take(&mut *buf)
                };
                let msg = ServerWsMessage::PixelUpdated {
                    pixels,
                    user_id: "batch".to_string(),
                    timestamp: chrono::Utc::now().to_rfc3339(),
                };
                if let Ok(json_str) = serde_json::to_string(&msg) {
                    let _ = state.broadcast_raw_tx.send(Arc::from(json_str));
                }
                let stats_msg = ServerWsMessage::StatsUpdated {
                    users_online: state.users_online.load(Ordering::Relaxed),
                    total_placed: state.total_placed.load(Ordering::Relaxed),
                    unique_contributors: state.unique_contributors.len(),
                };
                if let Ok(stats_str) = serde_json::to_string(&stats_msg) {
                    let _ = state.broadcast_raw_tx.send(Arc::from(stats_str));
                }
            }
        })
    }

    pub fn get_placed_pixels(&self) -> Vec<PixelPoint> {
        let mut result = Vec::new();
        for y in 0..CANVAS_HEIGHT {
            for x in 0..CANVAS_WIDTH {
                if let Some(p_idx) = self.canvas.get_pixel_index(x, y) {
                    if p_idx != 0 {
                        // Omitimos píxeles blancos vacíos por defecto para mantener respuesta compacta
                        result.push(PixelPoint {
                            x,
                            y,
                            color: palette_index_to_hex(p_idx).to_string(),
                        });
                    }
                }
            }
        }
        result
    }
}
