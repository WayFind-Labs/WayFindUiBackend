# Private child image foundation

Updated 5 December 2026. This is an opt-in backend foundation; the public UI
offers three optional photo slots behind its separate build flag. `ENABLE_PRIVATE_MEDIA_UPLOADS` defaults to
false. Do not enable it until a private S3-compatible bucket, credentials,
32-byte base64 `MEDIA_ENCRYPTION_KEY`, and key ID are configured and tested.

For the selected Cloudflare R2 bucket, set `MEDIA_S3_ENDPOINT` to the account
endpoint without `/wayfind`, and set `MEDIA_S3_BUCKET=wayfind`. The R2 adapter
uses region `auto` with path-style addressing. An R2 token needs Object Read &
Write permission scoped to this bucket; put its Access Key ID and Secret Access
Key in `MEDIA_S3_ACCESS_KEY` and `MEDIA_S3_SECRET_KEY`. A local encryption key
and key ID have been generated in ignored backend `.env`; keep the same values
in the deployment secret store and preserve old keys during rotation. The
public deployment remains disabled until its runtime secrets and the visible
browser-to-gateway upload path are verified.

On 4 December 2026, a synthetic 80×80 image passed R2 encrypted upload,
private ciphertext readback, AES-GCM decryption, and deletion. The former
`r2.dev` URL denied the known test object with HTTP 401 while it existed.
No child image was used. The bucket owner reported public URL and custom
domain access disabled. The upload flag remains off.
The gated FastAPI HTTP upload, admin image readback, and delete routes also
passed with a synthetic image against real R2 and Neon. The route required
privacy acknowledgement; private readback required the admin key and set
`Cache-Control: no-store`. The test used a synthetic session receipt and
removed the object and report. A real browser/session journey remains open.
On 5 December, migration 011 added one face, one left-hand, and one right-hand
slot per active case. An opt-in synthetic HTTP test uploaded all three to R2,
read their encrypted objects through the admin route, rejected a duplicate,
and deleted them. The new session-bound GET returns only filled slot names.

## Scope and acknowledgement

- A finder can add a face, left-hand, or right-hand image only after confirming a found-child
  report. A parent or guardian can add one only after confirming a missing-child
  report or advance registration. The gateway checks the current session's
  server-owned receipt and that the durable case is still active. A reference
  typed by the browser does not authorize an upload.
- The upload request sends raw image bytes with an image MIME type, an
  `image_kind` and exact `case_reference` query value, plus `X-Privacy-Acknowledged: true`. It requires an explicit acknowledgement. Public UI copy must
  say the image will be stored privately in encrypted form and may be reviewed
  for child-safety case work. It must not imply guardianship was verified or
  that a finger photo is a usable fingerprint scan. No matching is active.
- The session bearer token gives temporary write access to that session's
  committed case. The sole admin key is required for private readback and
  deletion. Readback decrypts in memory and returns `Cache-Control: no-store`.
  There is no public image listing, retrieval, or object URL.

## Processing and storage

- Accept still JPEG, PNG, or WebP bytes up to 10 MB and 12 megapixels in a
  bounded in-memory request body. Multipart temporary-file spooling is not used. Decode
  rather than trusting the MIME header. Reject animation and invalid images.
- Re-encode one oriented RGB JPEG without source EXIF or other source metadata.
  This removes embedded location data before encryption.
- Encrypt normalized bytes with AES-256-GCM, a fresh 96-bit nonce, and asset ID
  as authenticated associated data. Store ciphertext in a private S3-compatible
  bucket over HTTPS. Store only the opaque object key, nonce, key ID, dimensions,
  case linkage and acknowledgement version in Neon. Keys stay in secret config.
- The upload receipt is issued only after both object upload and metadata write
  succeed. If metadata fails, the gateway attempts to remove the object.
  A failed storage dependency returns an error; it never invents a receipt.

## Access, retention, and deletion

- Admin deletion removes the object and marks metadata deleted. Found and
  missing report closure, and advance-registration withdrawal, first block new
  image writes, delete active objects and then remove child details. A failed
  object deletion leaves closure retryable. Non-identifying closure references
  are retained. The asset
  ID is never reused. Key rotation needs a controlled re-encryption procedure;
  changing the configured key alone would make old images unreadable. A new
  active `MEDIA_ENCRYPTION_KEY_ID` and key can be configured while prior keys
  remain in `MEDIA_DECRYPTION_KEYS` as a JSON map. New uploads use the new key;
  old assets remain readable only while their old key is retained. Removing an
  old key requires re-encrypting or deleting every asset that names it.
When private image or embedding services are enabled, gateway readiness now
checks every active asset's key ID against the current key and old-key ring;
missing or malformed keys make readiness fail. This catches accidental early
key retirement, but does not re-encrypt assets or prove provider backup expiry.
- The intended policy is to delete case images when a found or missing case
  closes or a registration is withdrawn. Backup expiry, key rotation and live
  object-store verification are **not implemented**. Keep uploads disabled in
  deployment until those controls and storage checks are ready.
- The storage rollout must verify that object versioning or backups cannot
  restore a deleted image indefinitely. The target is no retained image copy
  more than 30 days after case closure or withdrawal. Provider lifecycle rules
  and restore behavior must be tested before making this public claim.
- A finger photo may not contain usable ridge detail. Future embedding and
  matching work must evaluate quality and false matches using synthetic or
  consented test material. Neither an embedding nor a similarity score proves
  identity.

## Face vectors (disabled)

Migration 005 creates `private_face_embeddings`, separate from report payloads
and public receipts. The opt-in `ENABLE_BIOMETRIC_EMBEDDINGS` routes require a
dedicated `BIOMETRIC_WORKER_KEY`. They accept only the pinned 128-value,
L2-normalized face model format and encrypt float32 bytes with AES-GCM before
Neon storage. Readback requires an explicit list of at most 20 asset IDs and
returns only active face vectors. Deleting a source image deletes its vector in
the same database transaction. A synthetic Neon test verified encrypted save,
candidate readback, and deletion. No worker currently connects model output to
this table in deployment, and no public search or match decision uses it.
Migration 006 adds a durable lease/retry queue. Face uploads can create one job
in the same metadata transaction when embedding is enabled. The separate
`services.face_embedding_worker` process decrypts a private image in memory,
calls the isolated face service, and writes the encrypted vector. A no-face
response is terminal; transient model/storage failures retry with bounded
backoff. Source image deletion removes its job and vector. A synthetic Neon
test verified job claim, completion and cleanup. On 4 December 2026, an
opt-in rehearsal used OpenCV's standard adult sample, real encrypted R2
storage, the Neon job queue and the local isolated model HTTP service. The
worker completed one job, saved an encrypted vector, and the test removed its
object, metadata, vector and synthetic report. This demonstrates the technical
pipeline, not child-age accuracy or operational throughput. Worker restart
supervision and resource measurement remain open; flags stay disabled.
An additional synthetic R2/Neon rehearsal forced one model HTTP failure,
verified the durable pending job and delay, then used a new worker instance
to complete it. The test advanced only its own retry timer and removed all
synthetic data. This checks application-level retry persistence, not process
supervision or performance under load.
