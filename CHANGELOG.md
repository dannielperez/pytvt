# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Fixed
- **`NET_SDK_DEVICEINFO` was 12 bytes smaller than NetSDK 1.3.2 writes (memory safety).**
  The 1.3.2 (20251023) header declares `localVideoInputNum`/`netVideoInputNum` as `unsigned int`,
  so the native struct is 440 (0x1B8) bytes, and `libdvrnetsdk.so` memsets/copies 0x1B8 bytes into
  `lpDeviceInfo` on `NET_SDK_Login`, `NET_SDK_LoginEx` and `NET_SDK_GetDeviceInfo`. The ctypes
  struct was 428 bytes, so every call overran the Python heap block. A trailing
  `_native_tail_reserve` (12 bytes) now brings `sizeof` to 440. Field decoding is unchanged;
  `platform_sdk` `_structure_to_dict` skips `_`-prefixed padding fields.
- **`NvrClient.set_alarm_server` reset the schedule to "none" (CAPTURED live, 2026-10-12).**
  `queryAlarmServerParam` reports the schedule as a GUID, but `editAlarmServerParam` takes the
  schedule **name**, as the shipped web client does (`app/AlarmCfg/alarmServer.js`). A GUID written
  back verbatim was not recognised: the recorder stored the null schedule `{00000000-…}` and kept
  sending heartbeats but no alarms. A GUID is now resolved to its name through `queryScheduleList`
  (case-insensitive). An unknown GUID raises `NvrApiError` before anything is written. The null
  GUID and plain names pass through unchanged.

### Added
- **Runtime plate-stream lifecycle (UNIT-validated against recorded pytvt-runtime wire).**
  `RuntimePlateEventStream` now exposes `liveness` (`RuntimePlateLiveness`, `state` one of
  `RuntimePlateStreamState`: fresh/active/quiet/suspect/recovering/degraded/unknown) parsed leniently
  from start/poll/ack results; a runtime that omits it reports `unknown` and nothing raises. New
  explicit `detach()` (local only; the subscription and its buffered/unacked events stay in the
  runtime for the next owner) and `stop(timeout_ms=None)` (destroy). `close()` keeps its rule
  (detach when an acked delivery is pending/uncertain, else stop) and gains `timeout_ms`, as does
  `ack()`. `subscribe_plate_events(..., consumer_fencing=True)` adopts the runtime-minted
  `consumer_generation` and sends `consumerGeneration` on poll/ack/stop; a superseded handle gets
  `RuntimeStaleConsumerError` (`RuntimeErrorKind.STALE_CONSUMER`), is closed and never retried.
  Default (unfenced, no timeouts) wire is unchanged. Contract: `docs/runtime_plate_stream_ownership.md`.
- **IPC HTTP POST capability summary (DOC/UNIT-validated, not live-captured)** (`web_api/http_post.py`).
  `summarize_http_post_capability(config)` returns a frozen `HttpPostCapability` (schema v1/v2,
  `max_targets`, listed/enabled counts, `empty_slot_ids`, `unlisted_slots`, `free_slots`) derived
  only from an already-parsed `IpcHttpPostConfig`. No new device command is sent. `write_supported`
  is always `False` with `WRITE_UNSUPPORTED_REASON` ("TVT has not documented SetHttpPostConfig"):
  there is still no write wrapper, and the guard test asserting that is kept.
- **IPC HTTP vehicle push metadata (DOC/UNIT-validated, not live-captured)** (`vehicle_push.py`).
  `parse_ipc_vehicle_push` now also fills `declared_plate_char_count`, `plate_rect` (normalized
  0–10000 corners), `plate_size`, `full_image_size`, `plate_color_code` and `edge_match`
  (`whiteList`/`blackList` only). Fields whose meaning or vocabulary the OEM reference does not
  document (`carAttr/*`, `carRect/*`, `plateStyle`, `vehiceColor`, `plateColorRate`, …) are kept
  as raw strings in the new `PlateEvent.vendor_attributes`. Colour/type enums stay `UNKNOWN`. New
  `PlateEvent.source_device` (`PlateSourceDevice`) carries the sender's self-reported name, MAC,
  serial and IP for cross-checks only. The new fields are best-effort: a duplicated, conflicting,
  out-of-range or over-128-character value is dropped and named under `("_dropped", field)` in
  `vendor_attributes`, never raised and never added to `warnings`. Payloads accepted before decode
  to identical values for every previously decoded field; `warnings` and `is_partial=False` are
  unchanged. See `docs/ipc-vehicle-http-push.md`.

- **Read-only IPC HTTP POST config inspection (DOC-derived, UNIT-only)**
  (`web_api/http_post.py`). `WebApiClient.query_http_post_config()` sends `GET /GetHttpPostConfig` and
  returns a frozen `IpcHttpPostConfig`: the v1 `httpPost` block and the v2 `httpPostV2` `urlList` slots.
  Each slot is an `IpcHttpPostTarget` with enabled/protocol/host/port/path/keepalive/heartbeat, data types
  (`subscribeDateType` or `subDataType`) and subscribed events. Credentials are never stored; only
  `has_username`/`has_password` are kept. A query string is removed from `path`. Unknown leaves are kept as
  a bounded `unknown_fields` list with secret-looking keys dropped. An unrecognised shape raises
  `NvrApiResponseShapeError`. Parsing is hardened: 256 KiB cap, DOCTYPE/ENTITY rejected, 2048-element cap.
  Pure `http_post_target_matches()` reports `MATCH`/`DIFFERS` (with the fields that differ)/`THIRD_PARTY`/
  `NOT_CONFIGURED`. The shape comes from an OEM reference, not from installed cameras. No Set/write method
  is provided. See `docs/ipc-http-post-config.md`.
- **NVR Alarm Server alarm push (CAPTURED live, 2026-10-12)** (`alarm_protocol.py`). The NVR alarm body is
  `<config>` (no namespace) with `<alarmStatusInfo>`, a `<DataTime>` and a nested `<DeviceInfo>`. Each
  alarm element carries `id` (the **1-based channel shown in the NVR UI**, verified against the
  recorder's inventory) and `name` (the camera's name); `true` raises and `false` **explicitly clears**.
  Parsed as `parsed["dialect"] = "nvr"` with `name`, `channel_display` and `channel_index` per alarm,
  `parsed["cleared_alarms"]`, and `ParsedAlarmFrame.channel` = the **0-based** index (UI channel − 1),
  consistent with the binary frame. Elements outside the IPC document (e.g. `frontOfflineAlarm`) stay
  `xml_<name>`. The documented IPC dialect still does not interpret `id`.
- **NVR Alarm Server heartbeat (CAPTURED live, 2026-10-12)** (`alarm_protocol.py`). A real TVT NVR
  heartbeat is `<DeviceInfo>` at the XML root, with no `<config>` wrapper or namespace and an optional
  XML declaration, using `DeviceName`/`SN` capitalisation and a colon MAC, posted to
  `/SendAlarmStatus` as `application/soap+xml`. It is now parsed as `heartbeat` with `device_id` = SN.
  `<DeviceInfo>` field names match case-insensitively. A `<DeviceInfo>` root never yields an alarm:
  the NVR alarm body is still uncaptured and stays `unknown`. Fixtures are sanitised captures
  (`tests/fixtures/alarm_server/nvr_captured_heartbeat*_http.bin`).
- **Alarm-server XML push parsing** (`alarm_protocol.py`). `parse_alarm_frame` now
  recognises the **documented** TVTAPI v1.9 (IP media device) push: `POST
  /SendAlarmStatus` with a `<config xmlns="http://www.ipc.com/ver10">` body carrying
  `<alarmStatusInfo>`, `<dataTime>` and `<deviceInfo>`, and the `<deviceInfo>`-only
  heartbeat. New `parse_format` values `xml` / `http_xml`; active alarms are listed in
  `parsed["active_alarms"]` (element name, raw `id`, code), with `device_id` = serial
  (or MAC). New `split_alarm_frame()` yields one frame per active alarm. Not
  interpreted because the document does not specify them: whether `id` is a channel,
  the `dataTime` timezone, and whether a cleared alarm is pushed as `false`. Any other
  XML document (including the not-yet-captured NVR / NVMS-9000 push dialect) is returned
  as `unknown` with diagnostics. DOCTYPE/ENTITY declarations and oversized bodies are
  refused. Fixtures are the vendor's documented examples (`tests/fixtures/alarm_server/`).


- `DeviceSession.query_platform_access()` — read the recorder's Platform Access
  (auto-report) settings over the NetSDK session via `NET_SDK_ApiInterface`
  (`queryPlatformCfg`), so it works LAN-direct and NAT-tunnelled (serial-only
  recorders). Returns the same `PlatformAccessConfig` as
  `NvrClient.query_platform_access()`; a non-success device status raises
  `NetSdkError`.
- `DeviceManager.query_platform_access()` → `PlatformAccessResult` (NetSDK
  backend; the HTTP bridge backend returns `success=False` rather than raising).
- `pytvt.platform_access.parse_platform_access_config()` / `response_status()`
  — the shared lenient XML parser both transports now use.

### Fixed

- `NET_SDK_CaptureJPEGData_V2` was bound with a phantom `LPNET_SDK_JPEGPARA`
  argument (six parameters). NetSDK 1.3.2 declares five —
  `(lUserID, lChannel, sJpegPicBuffer, dwPicSize, lpSizeReturned)` — so every
  parameter after the channel was shifted: the 4-byte JPEGPARA struct became
  the SDK's output buffer, the buffer address its length and the buffer length
  the `lpSizeReturned` pointer (a heap-corrupting write; the likely source of
  the historical "data API blocks/crashes, file API works" behaviour). The
  binding and `DeviceSession._capture_jpeg_data` now use the real five-argument
  contract, verified live against an N9000 recorder (valid frame in ~540 ms).
  `capture_jpeg(pic_size=…, pic_quality=…)` are retained as compatibility
  no-ops: the stream-less capture APIs take no size/resolution parameter and
  return the recorder/IPC's configured snapshot stream.
- Project NVR plate events (smart event 29) as observed on live recorders:
  fold basis-point `plateConfidence` (0-10000) onto the 0-100 contract, trust
  JPEG magic over a mis-tagged `iPicFormat=1` picture descriptor, and treat
  trailing NUL padding after the plate picture as benign instead of marking
  every event partial. Non-NUL trailing bytes are still reported.
- Strip C-buffer NUL padding that follows a complete JPEG in NetSDK
  `capture_jpeg()` results (both the in-memory and file capture variants), and
  tolerate the same padding in the runtime client's typed snapshot parser.
  UAT recorders returned `<jpeg>\x00`, which strict consumers rejected as an
  invalid snapshot fleet-wide. Payloads without a JPEG EOI marker are unchanged.
- Preserve zero-based PlatformSDK channel numbers in normalized inventory.
  Channel zero is now distinct from the `-1` unknown sentinel, allowing typed
  consumers to correlate a platform channel without inspecting vendor data.
- Classify empty, oversized, and malformed PlatformSDK capture buffers as typed
  `PlatformCaptureError` results that preserve the authenticated management
  session. A channel-specific media failure no longer forces an unrelated
  inventory or capture request to log in again.
- Normalize PlatformSDK in-memory JPEG captures that contain only NUL padding
  after the first JPEG end marker. Non-JPEG, truncated, or non-NUL-tailed
  buffers still fail closed with payload-free framing diagnostics.
- Preserve each PlatformSDK resource's canonical `guid` and `parent_guid` in
  normalized inventory snapshots. Consumers can now address channels for
  persistent JPEG capture without inspecting vendor `raw_data` or mistaking a
  process-local numeric node ID for a platform GUID.
- Treat recorder error `536870942` from `searchImageByImageV2` as an empty
  face-event window. Field validation proved the same command returns events
  and JPEGs for populated windows, so capability probes no longer depend on an
  event occurring during their one-second sample.
- Correct `NetSdkClient`'s `NET_SDK_SetConnectTime` binding contract: the
  vendor function's second argument is a connection retry count, not a receive
  timeout in milliseconds. Native callers now send the documented default of
  three retries instead of 5,000, can set `connect_retry_count` explicitly, and
  receive a deprecation warning when using the former `recv_timeout` keyword.
  The documented `wait_ms > 300` minimum is enforced before loading the native
  library.
- Add an opt-in file-first NetSDK JPEG path for legacy recorder firmware where
  `NET_SDK_CaptureJPEGData_V2` can block instead of returning an error. Process-isolated
  callers can now prefer `NET_SDK_CaptureJPEGFile_V2` while existing callers retain the
  in-memory-first default.

### Added

- **Persistent PlatformSDK JPEG capture.** `ManagementClient.capture_jpeg()`
  binds `Plat_CaptureJpgPictureDataEx`, addresses a channel by its platform
  GUID, and reuses the active management-server login. Buffer size and JPEG
  framing are validated, and typed operation failures distinguish channel-local
  errors that preserve the shared login from session-invalidating failures.
  Callers must retain process isolation because the synchronous vendor call has
  no cancellation primitive. Async and sync runtime clients expose the matching
  typed `capture_platform_snapshot()` operation with strict GUID, image-size,
  response, timeout, and immediate-admission validation.

- **Typed direct-login credential rejection** (`device_sdk`).
  `NetSdkClient.login()` now raises `NetSdkCredentialRejectedError` when the
  recorder explicitly rejects the account or password, while network and
  other transient failures remain generic `NetSdkError` values. Consumers no
  longer need to interpret vendor error codes outside `pytvt`.
- **NVR-side face detection / recognition over the web CGI API**
  (`xml_api.py`, `models.py`). `NvrClient` gains `query_ai_resource()` (the recorder's
  AI-compute pool + per-channel allocation — how a standard camera is turned into a
  face/AI channel), `query_nvr_face_detection()` / `set_nvr_face_detection()` (the
  "Enable Detection by NVR" switch + schedule; `queryBackFaceMatch` read paired with the
  `editRealFaceMatch` write), `query_face_match_config()`, `query_face_db_groups()`
  (allow/reject/limited groups), and a `channel_guid()` helper (now also populated on
  `Channel.guid`). New typed models: `AiResource`, `AiResourceChannel`,
  `NvrFaceDetectionConfig`, `FaceDbGroup`, `FaceEvent`. Live-validated against firmware
  `NVMS-9000` (reads + idempotent write-back). `search_face_events()` is included but
  **provisional** — the `searchSmartTarget` condition schema is firmware-specific and not
  yet captured. See `docs/FACE_RECOGNITION.md` for the full surface and validation status.
- **Alarm Server push configuration** (`xml_api.py`, `models.py`). `query_alarm_server()` /
  `set_alarm_server()` read and write the NVR's Alarm Server target (address/url/port/format,
  the decimal `alarm_types` pushed — `16` = face match — and heartbeat) via
  `queryAlarmServerParam`/`editAlarmServerParam`. New `AlarmServerConfig` model. Read and
  idempotent write-back validated live; enabling a real push target is not yet end-to-end
  tested (see docs).
- **AI/face alarm-server codes + a listener** (`alarm_protocol.py`, `alarm_server.py`).
  `TVT_ALARM_CODES` now maps the intelligent-analytics codes (face detect `0x0C`, face
  match `0x10`/`0x11`, tripwire, perimeter, vehicle/plate, …) so pushed AI events can be
  classified. New `AlarmServer` — a bounded threaded TCP receiver that binds the NVR's
  Alarm Server push port and delivers parsed `ParsedAlarmFrame`s to a callback (parsing
  stays transport-agnostic in `alarm_protocol`).
- **CLI face/AI subcommands** (`xml_api.py`): `ai-resource`, `face-detection <ch>`,
  `face-db`, and `alarm-server`.
- **Face-database group & person management** (`xml_api.py`, `models.py`).
  `create_face_group()` / `delete_face_groups()` (create/delete allow·reject·limited
  groups), `query_face_persons(group)` (people in a group; treats errorCode
  `536870942`/`536870947` as "0 people"), and `get_face_person_image()` (enrolled
  face JPEG). New `FacePerson` model. Group create→delete round-trip and person
  listing validated live; person *enrollment* (`createFacePersonnalInfo`, needs
  image+feature) and the WebSocket bulk import/export remain follow-ups.
- **Face-event search + snapshot retrieval** (`xml_api.py`, `models.py`).
  `search_face_events()` (now `searchImageByImageV2`, replacing the earlier
  provisional `searchSmartTarget` guess) returns the "By Event" face-event index —
  each `FaceEvent` carries `channel`, `img_id` and `frame_time` (the compact `<i>`
  records are decoded per the web client). `get_face_snapshot(ch, img_id, frame_time)`
  (`requestChSnapFaceImage`) fetches the cropped-face JPEG. Both **validated live**:
  the search count matched the web client and a fetch returned a real 464×464 JPEG.
  `FaceEvent` gains `img_id`/`frame_time`; `fetch_snapshots=True` eagerly populates
  `FaceEvent.snapshot`.

- **Typed, bounded license-plate smart-event ingestion**
  (`device_sdk/plate_events.py`, `DeviceSession.subscribe_plate_events`). Parses both
  direct-IPC event 20 and NVR event 29 callback layouts into immutable `PlateEvent`
  values with plate/confidence/direction, channel identity, original image, plate crop,
  and explicit partial-data warnings. Smart subscriptions are atomic and compensated on
  setup failure; callback buffers are copied within their native lifetime; malformed or
  oversized payloads are rejected; and a bounded `PlateEventStream` exposes drop/error
  telemetry instead of blocking the native callback. Additive and fixture-tested; no
  live subscription is enabled automatically.

- **Typed motion-detector configuration over the device SDK**
  (`device_sdk/client.py`). `motion_config()` reads `queryMotion` into a
  `MotionConfig` with device-specific sensitivity bounds, optional hold time and
  object filters, and the binary detector mask. `set_motion_config()` provides a
  guarded read-modify-write `editMotion` path with bounds/mask validation, no-op
  suppression, and read-back verification. Both direct and NAT sessions use
  `NET_SDK_ApiInterface`; no device HTTP session is required.

- **NetSDK 1.3.2 device-drop coverage** (`device_sdk/{bindings,types,constants,client}.py`).
  Binds the 22 functions new in the TVT NetSDK 1.3.2 native drop (headers vendored
  as reference at `tvt/docs/include_v1.3.2/`), grouped by capability:
  - _Access control:_ `unlock_door_ex` (`NET_SDK_UnlockAccessControlEx`, per-lock),
    `rolling_gate_control` (`NET_SDK_RollingGateControl`), `call_log`
    (`NET_SDK_GetCallLog`, intercom call history with pagination).
  - _Users:_ `device_users` (`NET_SDK_GetDeviceUsers`), `modify_integrate_user`
    (`NET_SDK_ModifyIntegrateUser`).
  - _NVR channels:_ `online_channels` (`NET_SDK_QueryOnlineChlList`),
    `nvr_channel_info` (`NET_SDK_GetNvrChlInfo`).
  - _Recording status:_ `record_status` / `record_status_ex`
    (`NET_SDK_GetRecordStatus[Ex]`), `record_devices` (`NET_SDK_GetRecordDevice`),
    `playback_sync_handle` (`NET_SDK_GetPlayBackSyncHandle`).
  - _Thermal:_ `capture_thermal_jpeg` (`NET_SDK_CaptureThermalJpeg`).
  - _Cloud upgrade:_ `cloud_upgrade` / `cloud_upgrade_node` /
    `cloud_upgrade_info` (`NET_SDK_CloudUpgrade[Node]`, `NET_SDK_GetCloudUpgradeInfo`).
  - _Smart-event config:_ `get_smart_event_config` / `edit_smart_event_config` /
    `edit_smart_event_point` (opaque device payload passthrough +
    `NET_DVR_IVE_POINT_T` geometry).
  - _Live/playback overlay + audio:_ `show_rule` / `show_rule_boxes`
    (`NET_SDK_ShowRule[BoxList]`), `start_voice_talk` (`NET_SDK_StartVoiceComTalk`,
    two-way audio), and client-level `subscribe_v2`
    (`NET_SDK_SetSubscribCallBack_V2`, process-wide event push).

  New result dataclasses (`CallLogEntry`, `CloudUpgradeStatus`, `DeviceUser`,
  `NvrChannelInfo`, `RecordDevice`, `RecordStatus`, `RecordStatusEx`) and enums
  (`RollingGateExecute`, `TripwireDirection`) are exported from
  `pytvt.device_sdk`. Every 1.3.2 symbol is bound only when the loaded
  `libdvrnetsdk.so` exports it; wrappers raise `NetSdkCapabilityError` on older
  drops, so the module stays backward compatible. Additive — no breaking changes.
  (The 3 functions removed in 1.3.2 — `NET_SDK_Find*VehiclePic*` — were never
  bound.)

- **Encode-config surface promoted to the `pytvt.device_sdk` package API**
  (`device_sdk/__init__.py`). `EncodeStream`, `NodeEncodeInfo`, `RecordSchedule`
  and `NetSdkError` are now importable from `pytvt.device_sdk` (and listed in
  `__all__`) instead of requiring a reach into `pytvt.device_sdk.client`.
  Additive; existing `.client` imports keep working.

### Fixed

- **Recorder-compatible JPEG capture fallback** (`device_sdk/{bindings,client}.py`).
  `DeviceSession.capture_jpeg()` now falls back from the in-memory
  `NET_SDK_CaptureJPEGData_V2` call to the SDK's bounded, temporary-file
  `NET_SDK_CaptureJPEGFile_V2` path. Some TVT recorder/firmware combinations
  reject the memory API while supporting the file API; callers keep the same
  bytes-returning interface and configured maximum-size bound.
- **Plate-event lifecycle hardening** (`device_sdk/client.py`,
  `device_sdk/plate_events.py`). Failed unsubscribe now preserves the live session
  handle for retry; multi-target registration has a finite aggregate setup deadline;
  successful close wakes blocked readers; and zero-byte image descriptors are exposed
  as explicit partial evidence.
- **Status Log parser tolerates a leading UTF-8 BOM** (`status_log.py`).
  A BOM-prefixed export (NVMS or Windows tooling that re-saved the TSV) made
  the header cell read `U+FEFF` + `No.`, dodging the header check and surfacing the
  header row as a junk unrecognized event. `parse_status_log()` now strips a
  leading BOM from the first line for both string and streamed input.

## [1.2.1] — 2026-06-28

### Fixed

- **PlatformSDK live online status** (`platform_sdk/platform_backend.py`).
  `list_resources_normalized()` (and the `list_devices_normalized()` /
  `list_channels_normalized()` views built on it) reported each node's
  **create-time** `nOnline` flag — which is typically all-offline at
  enumeration — and silently dropped the live `update_state` notifications
  (`nConnState` keyed by `ulNodeID`) that carry current connectivity. The
  normalizer now merges the **latest** `update_state` per node so `.online`
  reflects live state (`nConnState == 1` → online), preserving the create-time
  value only when no update arrived. Fixes wrong NVR/authority online counts in
  downstream consumers. Documented as a confirmed field bug in
  `docs/FIELD_LEARNINGS.md`; covered by a GOLDEN regression
  (`TestLiveOnlineMerge` in `tests/test_platform_sdk.py`).

## [1.2.0] — 2026-06-20

### Added

- **TVT alarm-server frame parser** (`alarm_protocol.py`). New `parse_alarm_frame(data: bytes) ->
  ParsedAlarmFrame` owns the alarm push/listener **wire format** (the `b"TVT\0"` magic, the
  little-endian struct layout, the length-prefixed/HTTP/JSON variants, and the `TVT_ALARM_CODES`
  table) — vendor protocol logic that previously lived hand-rolled in a downstream Django app
  (a consumer's `alarm_receiver`), now consolidated at the SDK boundary. Transport- and
  framework-agnostic: it returns wire fields only (`event_code`, `event_type`, `channel`,
  `device_id`, `parse_format`, `parsed`); source address / receive time / persistence stay with the
  caller. Never raises on malformed input (unparseable → `parse_format="unknown"` with a hex/ascii
  dump). Exported as `pytvt.parse_alarm_frame` / `pytvt.ParsedAlarmFrame`.

## [1.1.0] — 2026-06-20

### Added

- **Per-section fetch status on the platform inventory snapshot** (`platform_sdk/inventory.py`).
  `get_platform_inventory_snapshot()` now returns a `fetch_status` map alongside `capabilities`,
  reporting each section as `"ok"` / `"unavailable"` / `"failed"` via a new `_safe_call_status`
  helper. This lets a consumer distinguish a *confirmed-fetched empty* section from a *fetch
  failure* — the SDK-boundary half of a downstream consumer's "don't sweep on a failed fetch" fix
  (the consumer's platform sync already consumes it, with a backward-compatible fallback when the key
  is absent). `_safe_call` is retained unchanged for other callers. Backward compatible (additive key).
- **`query_channels` signals unrecognized response shape** (`xml_api.py`). On a `success` status,
  `query_channels()` now raises the new `NvrApiResponseShapeError` (an `NvrApiError` subclass) when
  the `queryDevList` payload has no `<content>` container, or declares `total="N">0` yet parses zero
  channel items — i.e. firmware shape-drift. Previously the `<item>` regex silently matched zero and
  returned `[]`, indistinguishable from a genuinely empty channel list (the residual false-empty risk).
  A genuine empty (`<content total="0">`) still returns `[]`. Callers can catch the subclass to treat
  shape-drift as a *fetch failure*, not a real empty.

## [1.0.0] — 2026-05-17

Major reorganization of the package into focused sub-packages ("lanes"). Public symbols remain
importable from the top-level `pytvt` namespace; only direct sub-module import paths changed.

### Changed

- **Module reorganization (breaking sub-module import paths):** `webapi` → `web_api`,
  `nvr_api` → `xml_api`, `management` → `platform_sdk`; the Net SDK and top-level SDK files merged
  into `device_sdk`; `platform_*` helpers moved under `platform_sdk/`; and CLI entry points moved
  into a new `pytvt/tools/` lane.
- **`sdk-local` backend reimplemented in pure Python** on top of the ctypes bindings — no Node.js
  or bridge scripts.

### Added

- **Capabilities + backend-strategy resolution:** `detect_capabilities`, plus `BackendFamily`,
  `IntegrationMode`, `CompositeStrategy`, `ExecutionPlan`, `resolve_backend`, and
  `resolve_execution_plan` for composite backend selection.

## [0.8.0] — 2026-04-24

### Changed

- **Python-only runtime hardening** — removed the final Node.js bridge runtime assumptions from the maintained repository contract. `sdk-local` remains as a backend name for compatibility, but is now permanently implemented through Python `ctypes` only.
- **CLI production hardening** — `scan-nvr` now supports explicit timeout control, raw JSON output, and failure exit codes suitable for automation. Added `pytvt doctor` for SDK/environment diagnostics.
- **Release policy enforcement** — repository guardrails now cover `.gitignore`, pre-commit checks, repository scans, and wheel inspection so JavaScript/npm artifacts cannot quietly return.

### Added

- **Python-only guardrails** — added a repository policy check script and pre-commit configuration that fail on staged `*.js`, `*.mjs`, `*.cjs`, `package.json`, and `package-lock.json` files.
- **Compatibility contract tests** — added a locked legacy `scan_nvr` payload fixture to ensure the Python implementation preserves the historical bridge JSON shape.
- **Packaging safety checks** — tests now verify that built wheels contain no JavaScript/npm artifacts and no bundled native SDK binaries.
- **Documentation refresh** — updated package, contributor, tooling, and research docs to reflect the current Python-only runtime contract and current management/runtime surface.

## [0.7.0] — 2026-04-24

### Added

- **PlatformSDK backend** (`pytvt.management.ManagementClient` with
  `backend_mode="platform_sdk"`). Wraps TVT NVMS `libPlatClientSDK.so` /
  `PlatClientSDK.dll` (20250115 release) through `ctypes`, adding async
  callback dispatch, resource/server enumeration, and credential-safe
  normalized models.
  - `platform_constants` — message-type / connect-state / node-type /
    device-type / alarm-host-type name tables plus permission bitmask
    decoders (`decode_system_rights`, `decode_area_rights`) and
    `redact_sensitive()`.
  - `platform_models` — frozen dataclasses `PlatformResource`,
    `PlatformServer`, `PlatformAlarmZone`, `PlatformUser`,
    `PlatformPermissionGroup` (the user model never exposes passwords).
  - Read APIs: `list_resources[_normalized|_tree]`, `list_areas`,
    `list_devices_normalized`, `list_channels_normalized`,
    `find_resource_by_guid`, `find_resource_by_name`, `list_servers`,
    `list_transfer_servers`, `list_storage_servers`, `list_access_servers`,
    `list_alarm_servers`, `list_tv_wall_servers`,
    `list_intelligent_analysis_servers`, `list_alarm_zones`,
    `list_server_connection_events`.
  - Write scaffolds (`create_user`, `create_permission_group`,
    `create_transfer_server`, `create_tv_wall`, `add_device`) default to
    `dry_run=True` and refuse real mutations.
  - Unreachable APIs (`list_users`, `list_permission_groups`,
    `list_logs*`, `list_tv_walls`, `list_alarm_events`,
    `list_active_alarms`) raise `CapabilityNotAvailable` with an
    explanation instead of failing silently.

- **Phase 2 operational-intelligence modules** (read-only, pure-data):
  - `pytvt.platform_topology` — `PlatformSite` dataclass +
    `build_site_topology()`. Groups areas/devices/channels/zones
    deterministically; orphans collected under a synthetic site.
  - `pytvt.platform_health` — `PlatformDeviceHealth` dataclass +
    `compute_device_health()`. Computes ONLINE / DEGRADED / OFFLINE from
    device/channel online flags and alarm events.
  - `pytvt.platform_alarms` — `PlatformAlarmEvent` dataclass +
    `normalize_alarm_events()`. Maps raw alarm rows into
    `intrusion | line_crossing | offline | motion | unknown` with a
    `low | medium | high` severity.
  - `pytvt.platform_classification` — heuristic `classify_resource()`
    returning `{type, confidence, signals}` using dev type + channel
    count + name patterns.
  - `pytvt.platform_capabilities` — `detect_capabilities()` probes each
    read method and reports reachability.
  - `pytvt.platform_inventory` — `get_platform_inventory_snapshot()`
    stitches all layers into a single JSON-safe dict; tolerates missing
    capabilities.

- **`tools/validate_platform_inventory.py`** — live smoke-test CLI.
  Credentials are read from environment variables (optionally from a
  `.env` file) via `python-dotenv`; passwords are never accepted as CLI
  flags. Adds `--topology`, `--health`, `--alarms`, `--summary`, and
  `--json` output flags.

- **Tests**: 35 unit tests for the PlatformSDK backend
  (`test_platform_sdk.py`) and 22 tests for the Phase 2 modules
  (`test_platform_operations.py`). All mock-based; no live dependency.

- **Docs**: `docs/platform_sdk.md` capability matrix with validation
  guidance. PII-free.

### Changed

- `ManagementClient` now exposes the read-only PlatformSDK passthroughs
  listed above via `_platform_call`, behind the pre-existing
  `backend_mode="platform_sdk"` selector. Legacy `native_protocol` and
  `sidecar` backends are unchanged.

### Security

- Snapshot / validator output is scrubbed via `redact_sensitive()` —
  fields named `password`, `passwd`, `pwd`, `secret`, `token`,
  `api_key`, `apikey` are replaced with `"<redacted>"`.
- `PlatformUser` intentionally does not expose `Plat_UserInfo.password`;
  only a boolean `has_password` flag.

## [0.6.2] — 2026-04-17

### Added

- **Platform Access (Auto Report) CGI methods** on `NvrClient`
  - `query_platform_access()` → `PlatformAccessConfig` — read the NVR's CMS/NVMS5000 registration settings
  - `set_platform_access(enabled, server_address, port, report_id)` — configure or disable platform registration
  - `PlatformAccessConfig` dataclass — `enabled`, `server_address`, `port`, `report_id`
  - CGI endpoints: `queryAutoReportCfg` / `editAutoReportCfg`
  - 6 new tests covering query, set, round-trip, defaults, disabled state, and empty fields

## [0.6.1] — 2026-04-15

### Added

- **`NatConfig` dataclass** — response model for NAT/P2P cloud relay settings
  (`enabled`, `nat_serial`, `nat_status`, `visit_address`, `security_access`).
- **`WebApiClient.get_nat_config()`** — queries `/Network/NAT` (with
  `/Network/NATConfig` fallback) to retrieve the device's cloud P2P identifier
  (e.g. "NAAC909BNQGD") and NAT registration status. Parses multiple XML field
  name variants across firmware versions.
- **`diagnostics()` top-level accessor** — lazy import to avoid heavy ctypes
  probes at package import time.

### Changed

- Version bumped to 0.6.1.

## [0.6.0] — 2026-04-14

### Added

- **AutoNAT / P2P login** — wrap the vendor SDK's `NET_SDK_LoginEx` with
  `ConnectType.NAT` and `ConnectType.NAT20` for P2P device access without
  direct IP reachability. New `login_nat()` and unified `connect()` facade on
  `NetSdkClient`.
- **`TVTClient`** — convenience alias for `NetSdkClient` with `connect()`
  support.
- **NAT companion library validation** — `ensure_nat_support()` and
  `load_sdk(require_nat=True)` verify that `libNatClientSDK.so` is present
  before attempting NAT operations.
- **NAT-specific exceptions** — `NatUnavailableError`, `NatLoginFailed`,
  `NatTimeoutError` for granular error handling.
- **`ConnectionPool`** — thread-safe session pool with configurable
  `max_active_sessions`, `idle_timeout`, `reconnect_backoff`, and
  `keepalive_interval`. Background keepalive thread probes idle sessions;
  stale sessions are evicted automatically.
- **`connect_many()`** — bulk concurrent device connection via ThreadPoolExecutor.
  Returns structured `SessionResult` per device with target, success flag,
  latency, connection method, device info, and error detail.
- **`SessionMetrics`** — per-session observability: handshake time, idle duration,
  session duration, keepalive health, reconnect count.
- **`PoolStats`** — aggregate pool counters (active, idle, connects, failures,
  reconnects).
- **`pytvt connect` CLI** — single-device SDK or AutoNAT login with
  `--nat`/`--direct`, `--id`, `--nat-server`, `--nat-port`, `--nat-type` flags.
- **`pytvt connect-many` CLI** — bulk device connection from a JSON file with
  `--concurrency`, `--nat`, `--json` output, and tabular text output.
- **`DeviceManager` NAT integration** — `from_device()` classmethod,
  `connection_method`/`identifier` properties, NAT-aware `_auto_detect()`, and
  `connect()` routing for both direct and NAT sessions.
- **`DeviceEntry` model extensions** — new fields: `identifier`,
  `connection_method`, `nat_server`, `nat_port`, `connection_preference`,
  `last_connection_method`, `nat_capable`. `from_dict()` supports aliases
  (`id`, `uid`, `serial`, `sn`, `prefer`). `effective_connection_method`
  respects explicit preference.
- **ctypes bindings** — `NET_SDK_LoginEx` and `NET_SDK_SetNat2Addr` declarations
  in `netsdk/bindings.py`.
- **SDK capability documentation** — `src/pytvt/sdk/nat_capabilities.md`.
- **47 new tests** — connection pool lifecycle, keepalive, eviction, bulk connect,
  CLI parsers, model extensions. Total test count: 583.

### Changed

- `DeviceManager._get_netsdk_session()` now uses `client.connect()` (keyword-only)
  instead of `client.login()` for unified direct/NAT routing.
- `netsdk/loader.py` refactored companion loading into `_preload_companion_libraries()`
  with structured dependency groups and explicit NAT validation.
- `DeviceSession` now carries `connection_method`, `target`, `identifier`, and
  `handshake_duration_ms` metadata.

## [0.5.1] — 2026-04-14

### Changed

- **Release hardening for PyPI** — native TVT SDK components are now loaded only
  at runtime from explicit user-provided paths or environment variables.
- **SDK path configuration** — added `TVT_SDK_PATH` and `TVT_SCAN_SCRIPT`
  support across config loading, `DeviceManager`, `NetSdkClient`, and the
  legacy local Node.js bridge that existed in v0.5.1, while preserving env var
  compatibility for those historical workflows.
- **Packaging safety** — expanded build exclusions, MANIFEST rules, and
  `.gitignore` patterns to prevent native SDK binaries, headers, and local SDK
  workspaces from being published or accidentally committed.
- **Documentation** — clarified that the proprietary TVT SDK is never
  redistributed, documented runtime SDK setup, and separated SDK-backed
  features from SDK-free features.

## [0.5.0] — 2026-04-09

### Added

- **`DeviceManager` unified facade** — single API for TVT device operations with
  automatic backend selection. Probes native SDK availability first, then falls
  back to an SDK bridge service. Supports forced backend selection.
  - `device_info()`, `device_time()`, `snapshot()`, `rtsp_url()`, `ptz()`,
    `ptz_preset()`, `reboot()` — all return the same result types regardless
    of backend.
  - `available_backends()` — probe what's available on the current platform.
  - `Backend` enum, `NoBackendAvailable` exception.
- **`is_netsdk_available()` probe** — check if the native SDK is loadable without
  actually loading it (platform + architecture + file existence check).
- **Expanded netsdk loader** — searches explicit path/env var → SDK root →
  system. Added `_arch_dir()` for platform-specific directory selection,
  pre-loading of companion `.so` dependencies.
- **aarch64 support** — loader recognizes `linux-arm64` bin directory for ARM64 Linux.

### Changed

- `netsdk/__init__.py` now exports `is_netsdk_available` and `NetSdkUnavailable`.
- Public `__init__.py` exports `DeviceManager`, `Backend`, `NoBackendAvailable`,
  `available_backends`.

## [0.4.0] — 2026-04-08

### Added

- **`pytvt.netsdk` package** — ctypes bindings for the TVT NetSDK C++ library
  (`libdvrnetsdk.so`). `NetSdkClient` + `DeviceSession` with 25+ methods covering
  device info, PTZ, snapshots, RTSP URLs, alarms, recording, firmware, disks,
  users, time sync, and more.
- **`SdkHttpClient`** — typed Python client for an SDK bridge service with
  10 methods: `health()`, `scan()`, `device_info()`, `device_time()`, `snapshot()`,
  `rtsp_url()`, `ptz()`, `ptz_preset()`, `reboot()`.
- **Result dataclasses** — `DeviceInfoResult`, `DeviceTimeResult`, `RtspUrlResult`,
  `CommandResult` for SDK HTTP responses.
- **135 netsdk tests** + **26 SdkHttpClient tests** (161 new tests).

## [0.3.0] — 2026-04-07

### Added

- **`WebApiClient`** — TVT HTTP API (LAPI protocol) client with HTTP Basic auth.
  Per-device management: capability detection, device info, channels, disks,
  date/time, password management, image/stream/audio/OSD configuration, snapshots
  with RTSP fallback, recording status and search.
- **66 new tests** for the Web API client.

## [0.2.0] — 2026-04-06

First packaged release. Restructured from flat scripts into an installable Python
package with formalized architecture, new operator-facing features, and
comprehensive test coverage.

### Added

- **Scan diffing / change detection** — compare two JSON scan result files to detect
  device and camera changes between runs. New `pytvt-diff` CLI command with
  human-readable, JSON, and summary output modes. New library API:
  `diff_scans()`, `load_scan_file()`, `ScanDiff`, `DeviceDiff`.
- **Backend family / integration mode architecture** — formalized `BackendFamily`
  (protocol, sdk) and `IntegrationMode` (compat_bridge, direct_sdk) enums with
  `CompositeStrategy` for multi-backend fallback.
- **Execution plan layer** — `ExecutionPlan` dataclass and `resolve_execution_plan()`
  resolver that makes "what will be executed" explicit and inspectable before a
  scan runs.
- **Backend registry** — `register()` / `get()` / `dispatch()` dispatch table
  mapping (family, mode) tuples to scan callables, with default wiring at import time.
- **Research / reference isolation** — protocol reverse-engineering scripts moved to
  `research/` with clear warning headers. Import boundary enforced by test.
- **Typed exception hierarchy** — `PytvtError`, `BackendError`, `RegistryError`.
- **Comprehensive test suite** — 237 tests across 13 files covering protocol
  encryption, config precedence, models, scanner dispatch, CLI parsing, output
  formatting, discovery, SDK backends, architecture invariants, and scan diffing.
- **CI pipeline** — GitHub Actions running pytest + ruff on Python 3.10–3.13.
- **Contributor docs** — CONTRIBUTING.md with code tier guidance, PR template,
  issue templates.
- **`pytvt-diff` console script** — registered in pyproject.toml alongside the
  existing four CLI entry points.

### Changed

- **Package layout** — migrated from flat scripts to `src/pytvt/` installable
  package with hatchling build backend.
- **CLI decomposition** — split monolithic main.py into focused modules: cli.py,
  config.py, models.py, scanner.py, protocol.py, discovery.py, output.py,
  sdk_http.py, sdk_local.py, nvr_api.py, snapshot.py.
- **Data models** — replaced raw dicts with typed dataclasses (`ScannerConfig`,
  `DeviceEntry`, `CameraInfo`, `ScanResult`) with factory methods and serialization.
- **Backend normalization** — CLI backend strings (`protocol`, `sdk`, `sdk-local`,
  `both`) are normalized via `resolve_backend()` with backward-compatible aliases
  (`sdk_local` → `sdk-local`, `compat_bridge` → `sdk`, `direct_sdk` → `sdk-local`).
- **Node.js bridge (legacy)** — moved `scan_nvr.mjs` to `bridges/sdk_local/` with
  its own `package.json`, isolated from the Python package. This layout was
  later removed when `sdk-local` became Python-only.
- **README** — complete rewrite with architecture diagram, backend comparison table,
  integration mode explanations, full CLI reference, and project structure tree.

### Licensing

- Licensed under MIT starting from 1.0.0. Previous versions were AGPLv3.

[0.8.0]: https://github.com/dannielperez/pytvt/compare/v0.7.0...v0.8.0
[0.7.0]: https://github.com/dannielperez/pytvt/compare/v0.6.2...v0.7.0
[0.6.2]: https://github.com/dannielperez/pytvt/compare/v0.6.1...v0.6.2
[0.6.1]: https://github.com/dannielperez/pytvt/compare/v0.6.0...v0.6.1
[0.6.0]: https://github.com/dannielperez/pytvt/compare/v0.5.1...v0.6.0
[0.5.1]: https://github.com/dannielperez/pytvt/compare/v0.5.0...v0.5.1
[0.5.0]: https://github.com/dannielperez/pytvt/compare/v0.4.0...v0.5.0
[0.4.0]: https://github.com/dannielperez/pytvt/compare/v0.3.0...v0.4.0
[0.3.0]: https://github.com/dannielperez/pytvt/compare/v0.2.0...v0.3.0
[0.2.0]: https://github.com/dannielperez/pytvt/releases/tag/v0.2.0
