# Implementation changes

This log maps the implementation to `../IMPLEMENTATION_GUIDE.md`. The
registration, verification, and scan-transparency paths are integrated; the
evaluation suite and production key-management extensions remain out of scope.

## Implemented

| Area | Files | Status |
|---|---|---|
| Confidential registration | `backend/app/crypto/*.py`, `backend/app/registration.py`, `backend/app/chain_client.py`, `backend/app/api/v1/endpoints/registration.py`, `frontend/components/products/product-form.tsx`, `frontend/lib/metamask.ts`, `frontend/lib/api.ts` | EIP-712 prepare/sign/submit; confidential product description is encrypted into the IPFS object and omitted from REST product schemas and public product snapshots. |
| Product integrity | `backend/app/api/v1/endpoints/products.py`, `backend/app/schemas/product.py`, `backend/app/services/product_storage_service.py`, `frontend/components/products/product-card.tsx`, `frontend/components/products/product-details.tsx` | Removed database-only product creation and the legacy QR regeneration path for chain-registered products; signed product metadata cannot be edited through the legacy update endpoint. |
| Free verification | `backend/app/api/v1/endpoints/verification.py`, `backend/app/verification/*.py`, `backend/app/scanlog.py`, `backend/app/receipts.py`, `frontend/components/products/qr-verification-form.tsx`, `frontend/components/products/verification-result.tsx`, `frontend/lib/receipts.ts` | Verification uses read-only chain/IPFS checks, appends hashed/coarsened scan data, returns a signed receipt, and does not send a transaction. |
| Scan-log publication | `backend/app/logpub.py`, `backend/app/main.py`, `backend/app/core/config.py`, `README.md` | Background IPFS/IPNS publication with persisted progress and retry backoff. Publication errors do not fail verification requests. |
| Ethereum dependency compatibility | `backend/backend/requirements.txt` | Aligned Web3, `eth-account`, `eth-keyfile`, `eth-rlp`, `hexbytes`, and `ckzg` so the EIP-712 and chain client dependencies resolve together. |
| Monitoring and audit | `backend/app/monitor.py`, `backend/app/audit.py`, `backend/app/api/v1/endpoints/transparency.py`, `frontend/components/verifications/scan-log-dashboard.tsx`, `frontend/components/verifications/simple-verification-dashboard.tsx`, `frontend/components/verifications/verification-dashboard.tsx` | Added `/log/head`, an independent monitor CLI, omission/equivocation evidence helpers, and a frontend publication-status view. |
| Legacy verification removal | `backend/app/api/v1/api.py`, `backend/app/api/v1/endpoints/blockchain.py`, deleted `backend/app/api/v1/endpoints/verifications.py`, `frontend/app/verifications/result/[id]/page.tsx`, `frontend/lib/api.ts` | Removed legacy stateful verification APIs and callers; active QR scans use `/verify`. |
| Publication tests and docs | `tests/test_transparency_publication.py`, `README.md`, `CHANGES.md` | Added focused hash-only publication, monitor extension/fork, and audit evidence tests; documented configuration and scheduled monitoring. |
| Updated contract integration | `smart-contracts/hardhat.config.js`, `smart-contracts/test/AntiCounterfeit.test.js`, `backend/app/chain_client.py`, `backend/app/models/user.py`, `backend/app/core/security.py`, `backend/app/api/v1/endpoints/auth.py`, `backend/app/api/v1/endpoints/blockchain.py`, `../frontend/components/auth/login-form.tsx`, `../frontend/components/navigation/navbar.tsx`, `../frontend/components/blockchain/admin-dashboard.tsx`, `tests/test_chain_client_relayer.py`, `tests/test_wallet_auth.py`, `tests/test_contract_core_integration.py` | Compiles Solidity 0.8.24; recognizes rotated certifiers without granting application admin access; exercises manufacturer registration and free verification on an isolated Hardhat chain. |

## Remaining limitations

- Only `productDescription` is currently used as a confidential form field;
  extension fields remain disabled.
- `LocalKeyWrapper` is for development only. Production requires a KMS-backed
  wrapper, and the guide's separate key-release endpoint has not been added.
- The guide's registration component boundary is not yet implemented: the
  backend receives confidential product fields and generates the DEK and QR
  secret, rather than doing those steps in the frontend and key service.
- The guide's `eval/` datasets, paper-table generation, load/latency
  experiments, and full T1-T21 coverage are not implemented here.
- A new contract deployment is required for the EIP-712 registration interface.
- Scan-log publication is periodic. A signed receipt proves a scan was logged,
  but the system cannot prevent censorship before receipt issuance or provide
  censorship-resistant ordering without an operator-paid on-chain write.

## Validation

Focused Python transparency tests and frontend checks are run as part of this
change; results are reported with the task completion summary.

## Retailer record-only mode and scan-pattern change
- POST /verify accepts mode (full or record-only). record-only needs only PA1:<pid>, skips the secret and pattern checks, never activates, logs or receipts, and returns RecordValid at best (never Authentic). A copied identifier code passes this mode.
- p_pattern now counts the current scan's place and the scan itself.
- The first scan is decided atomically: append_registration_scan reads earlier scans and appends in one BEGIN IMMEDIATE transaction, so only one full-mode scan is first (covered by a concurrency test).
- Split label codes: the visible identifier code is PA1:<pid> and the scratch-off secret code is PS1:<hex32>. POST /verify now takes qr_id, qr_secret (required in full mode), mode, and lat/lon (full mode only); the old qr field and the combined payload are removed. The QR hash is sha256("<id>\n<secret>").
- Only the ID QR image is stored. The secret code/QR is returned once at registration (qrSecretCode, qrSecretImage), shown in a one-time dialog in the product form, and never stored.
- The products table was cleared for fresh testing (backup kept outside the repo); old QR codes no longer work.
