use super::*;
use crate::{
    config::AppConfig,
    state::{AppState, PlaceError},
};

async fn offline_client() -> MongoPersistence {
    MongoPersistence::new("mongodb://127.0.0.1:1", "collaboard_pixels").await
}

fn config() -> AppConfig {
    AppConfig {
        mongo_uri: String::new(),
        database_name: "collaboard_pixels".into(),
        host: "127.0.0.1".into(),
        port: 8000,
        canvas_width: 200,
        canvas_height: 200,
        cooldown_seconds: 5.0,
        batch_interval_ms: 50,
    }
}

fn pixel(color: &str) -> PixelRecord {
    PixelRecord {
        x: 199,
        y: 197,
        color: color.into(),
        user_id: "r3-prompt05-order".into(),
        timestamp: "2026-01-01T00:00:00Z".into(),
    }
}

#[tokio::test]
async fn startup_preserves_client_and_invalid_uri_blocks_admissions() {
    let offline = offline_client().await;
    assert!(offline.db.is_some());
    assert!(!offline.is_connected());
    assert!(matches!(
        offline.probe().await,
        Err(OperationError::Retry {
            disconnected: true,
            ..
        })
    ));
    assert!(offline.db.is_some());

    let invalid = MongoPersistence::new("malformed://uri", "collaboard_pixels").await;
    let (tx, _) = mpsc::channel(1);
    assert!(invalid.db.is_none());
    assert!(invalid.reserve(&tx, 1).is_none());
}

#[tokio::test]
async fn full_or_closed_admission_does_not_change_canvas_cooldown_or_ws() {
    let mongo = offline_client().await;
    let (tx, mut rx) = mpsc::channel(1);
    let state = AppState::new(config(), mongo, tx);
    state.apply_pixel(0, 0, "#EF4444", "first").await.unwrap();
    assert!(matches!(
        state.apply_pixel(0, 0, "#0EA5E9", "full").await,
        Err(PlaceError::PersistenceUnavailable)
    ));
    assert_eq!(state.canvas.get_pixel_index(0, 0), Some(4));
    assert_eq!(state.cooldown.get_remaining("full"), 0.0);
    assert_eq!(state.pending_batch.lock().unwrap().len(), 1);

    let first = rx.recv().await.unwrap();
    assert_eq!(first.sequence, 1);
    rx.close();
    assert!(matches!(
        state.apply_pixel(0, 0, "#0EA5E9", "closed").await,
        Err(PlaceError::PersistenceUnavailable)
    ));
    assert_eq!(state.canvas.get_pixel_index(0, 0), Some(4));
    assert_eq!(state.cooldown.get_remaining("closed"), 0.0);
    assert_eq!(state.pending_batch.lock().unwrap().len(), 1);
}

#[tokio::test]
async fn global_capacity_covers_events_held_by_worker_and_user_bytes() {
    let mongo = MongoPersistence::with_database(offline_client().await.db, 1);
    let (tx, mut rx) = mpsc::channel(2);
    let record = pixel("#EF4444");
    let index = AtomicCanvas::coords_to_index(record.x, record.y).unwrap();
    assert!(mongo.reserve(&tx, MAX_PENDING_USER_BYTES + 1).is_none());
    mongo
        .reserve(&tx, record.user_id.len())
        .unwrap()
        .commit(record, index);

    let active = rx.recv().await.unwrap();
    assert_eq!(tx.capacity(), 2);
    assert!(mongo.reserve(&tx, 1).is_none());
    drop(active);
    assert!(mongo.reserve(&tx, 1).is_some());
}

#[tokio::test]
async fn hydrate_respects_touched_pixels_even_when_the_accepted_color_is_white() {
    let mongo = offline_client().await;
    let (tx, mut rx) = mpsc::channel(3);
    let state = AppState::new(config(), mongo.clone(), tx);
    state.apply_pixel(0, 0, "#FFFFFF", "white").await.unwrap();
    state.apply_pixel(0, 0, "#0EA5E9", "blue").await.unwrap();
    state
        .apply_pixel(1, 0, "#FFFFFF", "white-two")
        .await
        .unwrap();
    let mut snapshot = vec![u8::MAX; TOTAL_PIXELS];
    snapshot[..3].copy_from_slice(&[4, 4, 4]);
    mongo.merge_snapshot(&state.canvas, &snapshot);
    assert_eq!(state.canvas.get_pixel_index(0, 0), Some(11));
    assert_eq!(state.canvas.get_pixel_index(1, 0), Some(0));
    assert_eq!(state.canvas.get_pixel_index(2, 0), Some(4));
    assert_eq!(rx.recv().await.unwrap().sequence, 1);
    assert_eq!(rx.recv().await.unwrap().sequence, 2);
}

#[tokio::test]
async fn same_coordinate_updates_use_fifo_and_keep_existing_ws_batch_and_cooldown() {
    let mongo = offline_client().await;
    let (tx, mut rx) = mpsc::channel(4);
    let state = AppState::new(config(), mongo, tx);
    let mut frames = state.broadcast_raw_tx.subscribe();
    state.apply_pixel(2, 3, "#EF4444", "red").await.unwrap();
    assert!(
        matches!(state.apply_pixel(2, 3, "#EF4444", "red").await, Err(PlaceError::Cooldown(value)) if value > 4.0)
    );
    state.apply_pixel(2, 3, "#0EA5E9", "blue").await.unwrap();
    assert!(frames.try_recv().is_err());
    assert_eq!(rx.recv().await.unwrap().record.color, "#EF4444");
    assert_eq!(rx.recv().await.unwrap().record.color, "#0EA5E9");
    let broadcaster = state.start_batch_broadcaster();
    let update = time::timeout(Duration::from_secs(1), frames.recv())
        .await
        .unwrap()
        .unwrap();
    let frame: serde_json::Value = serde_json::from_str(&update).unwrap();
    assert_eq!(frame["type"], "PIXEL_UPDATED");
    assert_eq!(frame["pixels"][0]["color"], "#EF4444");
    assert_eq!(frame["pixels"][1]["color"], "#0EA5E9");
    broadcaster.abort();
}

#[tokio::test]
#[ignore = "requires R3_PIXELS_MONGO_URI pointing to isolated p4r3cluster"]
async fn rs0_replay_and_stale_write_keep_the_newest_version() {
    let uri = std::env::var("R3_PIXELS_MONGO_URI").expect("URI del sandbox R3 requerida");
    assert!(uri.contains("replicaSet=rs0") && uri.contains("mongo-node-2:27017"));
    let mongo = MongoPersistence::new(&uri, "collaboard_pixels").await;
    let canvas = AtomicCanvas::new();
    let epoch = mongo.prepare(&canvas).await.unwrap();
    let (tx, mut rx) = mpsc::channel(2);
    let red = pixel("#EF4444");
    let index = AtomicCanvas::coords_to_index(red.x, red.y).unwrap();
    mongo
        .reserve(&tx, red.user_id.len())
        .unwrap()
        .commit(red, index);
    let red = rx.recv().await.unwrap();
    mongo.write(&red, epoch, OPERATION_TIMEOUT).await.unwrap();
    mongo.write(&red, epoch, OPERATION_TIMEOUT).await.unwrap();

    let next_epoch = mongo
        .db
        .as_ref()
        .unwrap()
        .collection::<Document>("r3_persistence")
        .find_one_and_update(
            doc! {"_id": "pixel_writer"},
            doc! {"$inc": {"epoch": 1_i64}},
        )
        .return_document(ReturnDocument::After)
        .await
        .unwrap()
        .unwrap()
        .get_i64("epoch")
        .unwrap();
    let mut blue = pixel("#0EA5E9");
    blue.user_id = "$user-literal".into();
    mongo
        .reserve(&tx, blue.user_id.len())
        .unwrap()
        .commit(blue, index);
    let blue = rx.recv().await.unwrap();
    mongo
        .write(&blue, next_epoch, OPERATION_TIMEOUT)
        .await
        .unwrap();

    // Replay from the earlier process after blue is confirmed. Both
    // the storage guard and exact-version majority reconciliation run.
    assert!(matches!(
        mongo.write(&red, epoch, OPERATION_TIMEOUT).await,
        Err(OperationError::Obsolete)
    ));
    let collection = mongo.db.as_ref().unwrap().collection::<Document>("pixels");
    let coords = doc! {"x": 199_i64, "y": 197_i64};
    assert_eq!(collection.count_documents(coords.clone()).await.unwrap(), 1);
    let persisted = collection.find_one(coords).await.unwrap().unwrap();
    assert_eq!(persisted.get_i64("r3Epoch").unwrap(), next_epoch);
    assert_eq!(persisted.get_str("color").unwrap(), "#0EA5E9");
    assert_eq!(persisted.get_str("author").unwrap(), "$user-literal");
}

#[test]
fn prepare_conflicts_are_retryable_but_authentication_is_permanent() {
    for code in [85, 86, 117, 276] {
        assert!(matches!(
            classify_code(code, false, true, false, false, true),
            OperationError::Retry {
                reason: "prepare_command",
                ..
            }
        ));
    }
    for code in [13, 18] {
        assert!(matches!(
            classify_code(code, false, true, false, false, true),
            OperationError::Configuration("authentication_or_authorization")
        ));
    }
}

#[tokio::test]
#[ignore = "requires R3_PIXELS_MONGO_URI pointing to isolated p4r3cluster"]
async fn single_flush_confirms_one_hundred_individual_records_in_fifo_order() {
    let uri = std::env::var("R3_PIXELS_MONGO_URI").expect("URI del sandbox R3 requerida");
    assert!(uri.contains("replicaSet=rs0") && uri.contains("mongo-node-2:27017"));
    let mongo = MongoPersistence::new(&uri, "collaboard_pixels").await;
    let pixels = mongo.db.as_ref().unwrap().collection::<Document>("pixels");
    let used_filter = doc! {"y": {"$gte": 145, "$lt": 155}};
    let used: Vec<Document> = pixels
        .find(used_filter)
        .await
        .unwrap()
        .try_collect()
        .await
        .unwrap();
    let free: Vec<_> = (145..155)
        .flat_map(|y| (0..200).map(move |x| (x, y)))
        .filter(|(x, y)| {
            !used.iter().any(|entry| {
                pixel_coordinate(entry, "x") == Some(*x) && pixel_coordinate(entry, "y") == Some(*y)
            })
        })
        .take(100)
        .collect();
    assert_eq!(free.len(), 100);
    let (tx, rx) = mpsc::channel(100);
    for &(x, y) in &free {
        let mut record = pixel("#0EA5E9");
        record.x = x;
        record.y = y;
        mongo
            .reserve(&tx, record.user_id.len())
            .unwrap()
            .commit(record, AtomicCanvas::coords_to_index(x, y).unwrap());
    }
    let (stop, shutdown) = watch::channel(false);
    let worker = mongo
        .clone()
        .start_batch_worker(Arc::new(AtomicCanvas::new()), rx, shutdown)
        .await;
    time::timeout(Duration::from_secs(18), async {
        while mongo.metrics().flushes == 0 {
            time::sleep(Duration::from_millis(25)).await;
        }
    })
    .await
    .unwrap();
    let snapshot = mongo.metrics();
    assert_eq!(
        (snapshot.confirmed, snapshot.pending, snapshot.flushes),
        (100, 0, 1)
    );
    assert_eq!(snapshot.failed + snapshot.unknown, 0);
    let filters: Vec<_> = free
        .iter()
        .map(|&(x, y)| doc! {"x": x as i64, "y": y as i64})
        .collect();
    let durable: Vec<Document> = pixels
        .find(doc! {"$or": filters})
        .sort(doc! {"r3Sequence": 1})
        .await
        .unwrap()
        .try_collect()
        .await
        .unwrap();
    assert_eq!(durable.len(), 100);
    for (index, (row, &(x, y))) in durable.iter().zip(&free).enumerate() {
        assert_eq!(
            (pixel_coordinate(row, "x"), pixel_coordinate(row, "y")),
            (Some(x), Some(y))
        );
        assert_eq!(row.get_i64("r3Sequence"), Ok(index as i64 + 1));
    }
    stop.send(true).unwrap();
    worker.await.unwrap();
}

#[tokio::test]
async fn aged_backlog_returns_503_without_painting_or_dropping_the_head() {
    use axum::{
        body::{to_bytes, Body},
        http::{Request, StatusCode},
    };
    use tower::ServiceExt;
    let mongo = offline_client().await;
    let (tx, mut rx) = mpsc::channel(2);
    let state = AppState::new(config(), mongo.clone(), tx);
    state.apply_pixel(0, 0, "#EF4444", "head").await.unwrap();
    *mongo
        .shared
        .progress
        .lock()
        .unwrap()
        .pending
        .get_mut(&1)
        .unwrap() = Instant::now() - Duration::from_secs(25);
    let response = crate::routes::create_router(state.clone())
        .oneshot(
            Request::post("/api/pixels/place")
                .header("content-type", "application/json")
                .body(Body::from(
                    r##"{"x":0,"y":0,"color":"#0EA5E9","user_id":"rejected"}"##,
                ))
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(response.status(), StatusCode::SERVICE_UNAVAILABLE);
    let body = to_bytes(response.into_body(), 1024).await.unwrap();
    let value: serde_json::Value = serde_json::from_slice(&body).unwrap();
    assert_eq!(value["type"], "ERROR");
    assert_eq!(state.canvas.get_pixel_index(0, 0), Some(4));
    assert_eq!(state.pending_batch.lock().unwrap().len(), 1);
    assert_eq!(mongo.metrics().rejected_age, 1);
    let head = rx.recv().await.unwrap();
    assert_eq!(head.sequence, 1);
    assert_eq!(mongo.metrics().pending, 1);
    drop(head);
    assert_eq!(mongo.metrics().pending, 0);
}
