# Barcode-Based Blockchain Anti-Counterfeit Application

A comprehensive web-based application that combines blockchain technology with barcode/QR code scanning to identify and prevent counterfeit products. The system leverages Ethereum blockchain for immutable product records and provides real-time verification capabilities.

###  Project Structure
```
root/
├── README.md                    # Complete documentation
├── setup.sh                     # Automated setup script
├── smart-contracts/             # Ethereum smart contracts
│   ├── contracts/              
│   │   └── AntiCounterfeit.sol # Main smart contract
│   ├── scripts/
│   │   └── deploy.js           # Deployment script
│   ├── test/
│   │   └── AntiCounterfeit.test.js  # Test suite
│   └── package.json            # Dependencies
├── backend/                    # Python FastAPI backend
│   ├── app/                    # Application code
│   │   ├── __init__.py
│   │   ├── main.py            # FastAPI application entry point
│   │   ├── api/               # API routes and endpoints
│   │   │   └── v1/
│   │   │       ├── endpoints/
│   │   │       │   ├── auth.py
│   │   │       │   ├── products.py
│   │   │       │   ├── users.py
│   │   │       │   └── verifications.py
│   │   ├── core/              # Core functionality
│   │   │   ├── config.py
│   │   │   ├── database.py
│   │   │   └── security.py
│   │   ├── models/            # Database models
│   │   │   ├── product.py
│   │   │   ├── user.py
│   │   │   └── verification.py
│   │   ├── schemas/           # Pydantic schemas
│   │   │   ├── product.py
│   │   │   ├── user.py
│   │   │   └── verification.py
│   │   └── services/          # Business logic
│   │       ├── blockchain_service.py
│   │       └── qr_service.py
│   ├── static/                # Static files
│   │   └── qr_codes/         # Generated QR codes
│   ├── uploads/              # File uploads
│   ├── .env                  # Local environment variables (not committed)
│   ├── requirements.txt     # Python dependencies
│   └── anticounterfeit.db  # SQLite database
```

### Technical Stack
- **Blockchain**: Ethereum (Solidity), Hardhat, Web3.js
- **Backend**: Python FastAPI, SQLAlchemy, SQLite (development)
- **Frontend**: Next.js 14, TypeScript, Tailwind CSS
- **Authentication**: JWT tokens with role-based access
- **QR Codes**: react-qr-code, qr-scanner
- **Database**: SQLite for development (easily switchable to PostgreSQL)


## Next Steps to Run the Application

### 1. Start the Blockchain Network
```bash
cd smart-contracts
npx hardhat node --hostname 0.0.0.0
```
This will start a local Ethereum network on port `8545`, accessible from the backend Dev Container at `http://host.docker.internal:8545`. Binding to `0.0.0.0` is for local development only; restrict access to port `8545` with your host firewall. If the backend runs directly on the same host as Hardhat, set `BLOCKCHAIN_RPC_URL=http://127.0.0.1:8545` instead.

### 2. Deploy Smart Contracts
Deploying creates a new, empty registry at a new address. See the migration
warning below before replacing an existing deployment. In a new terminal:
```bash
cd smart-contracts
npx hardhat run scripts/deploy.js --network localhost
```
The deployment signer must match `EXPECTED_DEPLOYER_ADDRESS` (or the default
address documented below). The constructor grants that signer the admin and
certifier roles; manufacturers are registered later by the certifier. The script
writes the new address to the smart-contracts `.env` and existing backend `.env`
files. Process environment variables take precedence, so clear any stale
`CONTRACT_ADDRESS` there, and restart the backend. Restarting a non-persistent
Hardhat node resets its chain and requires another deployment. On Windows
PowerShell, use `npx.cmd` if the `npx` script is blocked by execution policy.

### 3. Start the Backend Server
In a new terminal:
```bash
cd backend
python -m pip install -r backend/requirements.txt
cd backend
uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
```
The API will be available at `http://localhost:8000`
API documentation at `http://localhost:8000/docs`
Cloudinary credentials are optional for startup; QR image uploads that use
Cloudinary return `503 Service Unavailable` until all three
`CLOUDINARY_CLOUD_NAME`, `CLOUDINARY_API_KEY`, and `CLOUDINARY_API_SECRET`
settings are configured.

### 4. Start the Frontend
In a new terminal:
```bash
cd frontend
npm exec --yes --package=pnpm@12.18.0 -- pnpm install --frozen-lockfile
npm run dev -- --hostname 0.0.0.0
```
The application will be available at `http://localhost:3000`

In the VS Code Dev Containers, the frontend container stores Linux dependencies
in a Docker volume, separate from the host's `node_modules`, and installs them
with pnpm during `postCreateCommand`; the backend container installs
`backend/requirements.txt` during its own `postCreateCommand`. Rebuild the
frontend container after updating its Dev Container configuration so the volume
is mounted. After changing a dependency manifest, rebuild the relevant container
or run `npm exec --yes --package=pnpm@12.18.0 -- pnpm install --frozen-lockfile`
from the frontend folder in its container, or run the backend install command
from the repository root in the backend container. The `python` used for
`python -m pip` must be the same Python
used to launch Uvicorn.

##  Application Features

###  Authentication System
- User registration and login
- JWT token-based authentication
- Role-based access control (Admin, Manufacturer, Retailer, Distributor, Consumer)

###  Product Management
- Product registration with QR code generation
- Product verification and tracking
- Supply chain location updates
- Product history and analytics

###  Blockchain Integration
- Immutable product records on Ethereum
- Smart contract-based verification
- Real-time blockchain status monitoring
- Gas fee optimization

###  QR Code System
- Automatic QR code generation for products
- Mobile-responsive QR code scanning
- Real-time verification against blockchain
- QR code validation and security

### Dashboard & Analytics
- Real-time statistics and metrics
- Product verification history
- Blockchain network status
- User activity monitoring

##  Configuration Files

### Backend Configuration (`backend/.env`, next to the `app` package)
The API reads this `.env` file, not an `.env.example` file. Create it if it
does not exist; keep real secrets out of version control. The smart-contract
tooling has a separate `.env` in `smart-contracts`.

```env
DATABASE_URL=sqlite:///./anticounterfeit.db
SECRET_KEY=your-secret-key-here-change-in-production
ETHEREUM_NETWORK=localhost
BLOCKCHAIN_RPC_URL=http://host.docker.internal:8545
# Optional when CONTRACT_ADDRESS is set in ../smart-contracts/.env
CONTRACT_ADDRESS=your-deployed-contract-address
APP_ENV=development
KEY_WRAPPER_BACKEND=local
LOCAL_KEK_B64=
SCANLOG_DB_PATH=./scanlog.sqlite3
SCANLOG_HASH_SALT=
OPERATOR_SIGNING_PRIVATE_KEY=
IPFS_GATEWAY=http://127.0.0.1:5001
IPFS_PUBLIC_GATEWAY=https://ipfs.io/ipfs/
PIN_NODES=[]
GATEWAYS=[{"url":"https://ipfs.io","trusted":false},{"url":"https://dweb.link","trusted":false}]
REPLICATION_MIN=3
FETCH_TIMEOUT_S=3
FETCH_RETRIES=1
FETCH_BUDGET_S=2
STORAGE_RETRY_AFTER_SECONDS=30
IPNS_PUBLISH_LIFETIME=24h
IPNS_PUBLISH_TTL=1h
IPNS_KEY_NAME=scanlog
SCANLOG_PUBLISH_INTERVAL_SECONDS=300
BACKEND_PUBLIC_URL=http://localhost:8000
```

`LOCAL_KEK_B64` and `SCANLOG_HASH_SALT` must each be generated as independent,
high-entropy secrets for local development. `OPERATOR_SIGNING_PRIVATE_KEY`
must belong to a dedicated operator account, not a manufacturer or deployer.
All three values must be present for product registration and verification
receipts. To generate local values, run this from `backend/backend` and put each
output line in the ignored `.env` beside the `app` package:

```bash
python -c "import base64,secrets; from eth_account import Account; print('LOCAL_KEK_B64=' + base64.b64encode(secrets.token_bytes(32)).decode()); print('SCANLOG_HASH_SALT=' + secrets.token_hex(32)); print('OPERATOR_SIGNING_PRIVATE_KEY=' + Account.create().key.hex())"
```

Keep the values stable and do not commit them. The configured local key wrapper
is development-only; production startup rejects it until a KMS-backed wrapper
is installed.
The certifier must explicitly register each manufacturer on-chain before
product registration. The manufacturer signs the EIP-712 data and sends the
registration transaction using MetaMask, paying the transaction gas.
If a local Hardhat chain is reset and reuses a product ID, registration keeps the
old database product but clears its stale blockchain-ID link before linking the
new on-chain product. A pending signature for a registration absent from the
current chain must be discarded and created again.

### EIP-712 Product Registration

#### Certifier and manufacturer sign-in

The deployment signer receives the administrator and certifier roles in the
contract constructor. The deployment script defaults to requiring
`0x6b622927bbaDF0cA5720ae7639Fe96F360A41d42`; set
`EXPECTED_DEPLOYER_ADDRESS` in the smart-contracts environment to deliberately
use a different deployment signer. This is a guard, not a way to impersonate
that address: the configured network must supply its actual signer. The script
aborts before deployment if the signer does not match.

**Deployment compatibility:** the updated contract must be deployed before
using this flow. A deployed contract cannot be modified in place; deploying a
new one changes its address and starts a new product registry. Existing product
records, QR codes, signatures, and scan-log receipt domains remain bound to
the old contract and are not migrated automatically. Preserve the old contract
address, chain, database, scan log and keys if you need to verify old products.
Register them again on the new contract if you choose to move to it.
The verification pipeline requires the updated contract's `verifyProduct`
read method. Older deployments do not implement it and return a service error
instead of a counterfeit verdict. Do not switch an existing deployment without
preserving access to its old contract and products.

At `/admin/sign-in`, connect the deployment/certifier account and sign the
one-time MetaMask challenge. At `/admin`, enter the manufacturer's wallet and select a non-empty PDF or
image certificate, then approve the registration transaction in MetaMask. The
browser calculates the SHA-256 hash locally; it does not upload the file. The
hash is public on-chain, so retain the original file securely and consider
whether its hash could reveal sensitive information. Suspend temporarily blocks new
registrations and wallet sign-in; registering a suspended manufacturer again
reactivates it. Revocation is permanent in this contract. Neither action
invalidates products registered while that manufacturer was active.

The contract's default admin can rotate certifiers using `addCertifier` and
`removeCertifier` transactions. A newly added certifier can sign in and manage
manufacturers, but does not acquire application administrator privileges.
There is currently no role-rotation UI. Removing the certifier role invalidates
its existing wallet session on the next privileged request.

The additional `certifier` application role is stored as `CERTIFIER` in the
SQLAlchemy `userrole` enum. SQLite development databases need no migration;
if using an existing PostgreSQL database with the native `userrole` enum, back
it up and apply `ALTER TYPE userrole ADD VALUE IF NOT EXISTS 'CERTIFIER';`
before the first rotated certifier signs in.

The manufacturer signs in at `/login` using MetaMask after certification.
Wallet control is proved by a short-lived, single-use signed challenge; the
backend checks the contract role again for privileged requests. Password-only
sign-in does not grant administrator or manufacturer access. Challenges are
stored in the backend process: use one worker for this development flow, or
provide a shared replay-safe challenge store before running multiple workers.

Product creation uses `POST /api/v1/register/prepare`, MetaMask EIP-712 signing,
`POST /api/v1/register/transaction`, and a MetaMask transaction from the
manufacturer. After confirmation, `POST /api/v1/register/submit` checks the
transaction sender, calldata, receipt and event before saving the product.
MetaMask displays two separate approvals: the first signs the product's EIP-712
data without sending a transaction; the second sends the manufacturer-funded
transaction. Approve both to complete registration.
Keep the pending registration in the browser until finalization; preparations
are held in backend process memory and are lost on restart. The backend stores a canonical public
metadata document and AES-GCM-encrypted confidential fields in a pinned IPFS
object; the contract records its digest. The QR payload binds the product ID to
its secret. The SQL database is a listing/ownership cache, not the authenticity
source, and the confidential description is not returned by product APIs or
included in public snapshots. Chain-registered metadata is immutable through
the legacy product-update endpoints.

**Guide limitation:** the current development registration flow sends the
confidential description to the backend, which generates the QR secret and
DEK and uses a local KEK to encrypt/wrap the object. It does not yet implement
the guide's frontend-only plaintext/secret handling or separate key service.
Do not treat this development flow as meeting that confidentiality boundary.

To run the isolated contract/backend integration test after compiling:

```powershell
cd backend
$env:RUN_ISOLATED_HARDHAT_TEST = "1"
python -m pytest ..\tests\test_contract_core_integration.py -q
```

It starts its own temporary Hardhat chain and uses in-memory fake IPFS; it does
not exercise a live IPFS node or MetaMask.

Start IPFS Desktop and wait for its local Kubo node before using registration.
`IPFS_GATEWAY` is the **local Kubo API endpoint**, not a public read-only
gateway. Use `http://127.0.0.1:5001` when the backend runs on the same host as
IPFS Desktop. If the backend runs in a container, use a host-reachable address
such as `http://host.docker.internal:5001`. Keep the Kubo API private; anyone
who can access it can administer the node and its IPNS keys.

For redundancy, configure `PIN_NODES` with additional private Kubo APIs, for
example `[{"url":"http://pin-node:5001","trusted":true}]`. The local node pins
before registration continues; remote pins are attempted in the background,
so successful registration does not by itself guarantee replication. The
default `REPLICATION_MIN=3` requires the local node and at least two additional
nodes to be healthy. With only IPFS Desktop, the audit correctly warns that
the minimum is not met. Run periodically from `backend/backend`:

```powershell
python -m app.pinaudit --output pin_audit.csv
```

The audit checks registered objects and published scan-log index/segments,
repairs missing pins only from digest-verified content, and exits nonzero if
replicas remain below the minimum. The manufacturer can download an archive
using authenticated `GET /api/v1/register/object/{blockchainProductId}` and
store it as `<digest-without-0x>.bin`. Restore a registered object with
`python -m app.recover --archive <directory> --digest <hex-digest>`; recovery
checks the contract digest and file hash before pinning.

Verification tries the local Kubo API, configured trusted pin nodes, then the
configured untrusted public gateways, within `FETCH_BUDGET_S` (default 2
seconds). Gateway responses are always checked against the on-chain digest.
If no source is available, the result is `Inconclusive` with
`STORAGE_UNAVAILABLE`, no score, activation, scan-log entry or receipt.
A trusted source serving the wrong bytes, with no correct source, is reported
as `Counterfeit`/`IPFS_MISMATCH`; wrong bytes from public gateways alone never
produce that verdict. Public gateways learn which CID was requested.

The registered product's IPFS object is immutable and its CID digest is
anchored in the registration. Do not edit the signed metadata or regenerate its
PA1 QR code; use a new registration for a changed product record. IPFS objects
are public: only the encrypted confidential envelope may contain confidential
fields. Never put credentials, personal information, or plaintext
`productDescription` in public metadata.

### Scan-log publication, monitoring, and disputes

Every successful `/api/v1/verify` scan returns a signed receipt and appends
hash-only data to the local append-only scan log. Verification remains
off-chain and does not send transactions. Its first product-specific contract
read is `verifyProduct(productId)`, which fetches the registration record via
`eth_call`; it does not itself determine the final verification verdict.
The backend performs the IPFS, signature, QR-binding and risk checks. A separate backend task publishes
segments and a signed index to IPFS, then updates the stable IPNS key named by
`IPNS_KEY_NAME`. Publication failures are retried with exponential backoff and
do not affect scan results. `GET /api/v1/log/head` reports the latest locally
published head.

Verification history is scoped to the chain, contract and registration
commitment rather than product ID alone. Existing unbound scan rows at or
after a registration's on-chain timestamp are attributed to that registration
on its next verification; older rows remain in the append-only log. Legacy rows
do not record a registration identity, so their attribution is necessarily
timestamp-based and cannot distinguish registrations reused at the same time.

Run the standalone monitor from `backend/backend` on a separate machine or
independent service. Keep its state and evidence directory on durable storage:
`IPNS_KEY_NAME` (for example, `scanlog`) is only the local Kubo key label.
The monitor needs the public IPNS name returned as `ipnsName` by
`GET /api/v1/log/head`; retrieve and pin that value during trusted setup rather
than passing the local alias.
In PowerShell, inspect it with
`(Invoke-RestMethod -Uri "http://localhost:8000/api/v1/log/head").ipnsName`.
Alternatively, omit `--ipns-name` and let the monitor use the signed index CID
from the `/api/v1/log/head` response.

On Windows, the backend dev container's Python packages are not available to
the host's `python` command. Use Python 3.12 and install the backend requirements
in a user-local virtual environment before running the monitor:

```powershell
$venv = Join-Path $env:LOCALAPPDATA "venvs\productAuthentication-backend"
py -3.12 -m venv $venv
& "$venv\Scripts\python.exe" -m pip install -r requirements.txt
```

```powershell
$projectRoot = "D:\path\to\productAuthentication"
$backendDir = Join-Path $projectRoot "backend\backend"
$python = Join-Path $env:LOCALAPPDATA "venvs\productAuthentication-backend\Scripts\python.exe"
$headUrl = "http://127.0.0.1:8000/api/v1/log/head"
Push-Location $backendDir
try {
  & $python -m app.monitor --operator 0xPINNED_OPERATOR_ADDRESS `
    --head-url $headUrl `
    --ipfs-api http://127.0.0.1:5001 `
    --state monitor_state.json --evidence-dir evidence
} finally {
  Pop-Location
}
```

Replace `$projectRoot` and the operator address with your local project path
and independently pinned operator address. Do not run `python -m app.monitor`
from the virtual-environment directory: Python needs `backend/backend` as its
working directory to locate the `app` package. `--head-url` must be the API
endpoint, not an `/ipns/<name>` URL.

Schedule it (for example, every five minutes with Windows Task Scheduler or
cron). Exit code `0` means the observed publication extends prior state; `1`
means a verified anomaly was detected and evidence was written; `2` means the
publication could not be fetched. Preserve the monitor state independently
from the backend to detect history rewrites and split views.

To check a signed receipt for equivocation:

```powershell
python -m app.audit --operator 0xOPERATOR_ADDRESS `
  --receipt receipt-a.json --receipt-b receipt-b.json `
  --chain-id 31337 --contract-address 0xCONTRACT_ADDRESS
```

To check for omission, first save the current IPFS index JSON as
`published-index.json`, then run:

```powershell
python -m app.audit --operator 0xOPERATOR_ADDRESS `
  --receipt receipt.json --index published-index.json `
  --chain-id 31337 --contract-address 0xCONTRACT_ADDRESS
```

Evidence is written to `scan-evidence.json`. The monitor/audit tools do not
prevent censorship before a receipt is issued or establish ordering between
simultaneous scans. Between publications, omission is provable by receipt
holders; only an on-chain write would provide ordering and censorship
resistance, at operator-paid gas cost.

#### Operator key lifecycle

Use a dedicated operator signing key, separate from manufacturer and deployer
wallets. Its address is published by `/api/v1/log/head`; distribute that address
to monitors through a trusted channel. The current development implementation
loads the private key from the backend environment and does not integrate a
production KMS. Do not deploy it with an environment-backed key in production.

The monitor pins one expected operator address for a log. To rotate keys without
rewriting or invalidating history, start a new scan-log epoch: stop the backend,
preserve the old database, IPNS name, key, monitor state, and receipts; configure
a fresh `SCANLOG_DB_PATH`, a new `IPNS_KEY_NAME`, and the new operator key; then
restart and publish the new address. Run a separate monitor state for the new
epoch, and continue validating old receipts against the old operator. Reusing
the old log and IPNS name with a new signer is not supported.

##  Testing the Application

### Focused Backend Tests

From `backend/backend`, run the registration, verification, cryptography, and
transparency tests. The placeholder Cloudinary values prevent tests from
depending on a local Cloudinary configuration; these tests do not call the
service.

```powershell
$env:CLOUDINARY_CLOUD_NAME = "validation"
$env:CLOUDINARY_API_KEY = "validation"
$env:CLOUDINARY_API_SECRET = "validation"
python -m pytest ..\tests\test_crypto_primitives.py `
  ..\tests\test_ipfs_ipns_service.py `
  ..\tests\test_registration.py `
  ..\tests\test_verification_pipeline.py `
  ..\tests\test_scanlog.py `
  ..\tests\test_receipts.py `
  ..\tests\test_transparency_publication.py -q
```

### 1. Create a Test User
- Visit `http://localhost:3000/login`
- Click "Create a new account"
- Register with your email and password

### 2. Register a Product (Manufacturer Role)
- Login to the application
- Navigate to Products section
- Click "Register New Product"
- Fill in product details and sign the EIP-712 registration request in MetaMask
- Use the PA1 QR code returned after the relayed blockchain transaction

### 3. Verify a Product
- Use the QR scanner in the app
- Scan the generated QR code
- Allow location access; the verification result and signed receipt are returned
  without a blockchain transaction

### 4. Check Blockchain Status
- Monitor blockchain connection in the top bar
- View transaction history
- Check network status

##  Security Features

- **JWT Authentication**: Secure token-based authentication
- **Role-Based Access**: Different permissions for different user types
- **Input Validation**: Comprehensive validation for all inputs
- **SQL Injection Protection**: SQLAlchemy ORM protection
- **CORS Configuration**: Proper cross-origin resource sharing
- **Environment Variables**: Secure configuration management

## Production Deployment

### For Production Use:
1. **Database**: Switch to PostgreSQL
2. **Blockchain**: Deploy to Ethereum mainnet or testnet
3. **Environment**: Update all environment variables
4. **Security**: Change default secret keys
5. **SSL**: Enable HTTPS
6. **Monitoring**: Add logging and monitoring

### Recommended Cloud Services:
- **Frontend**: Vercel, Netlify, or AWS S3
- **Backend**: AWS EC2, Google Cloud Run, or Heroku
- **Database**: AWS RDS, Google Cloud SQL, or managed PostgreSQL
- **Blockchain**: Infura, Alchemy, or your own Ethereum node


### Common Issues:
1. **Port Already in Use**: Change ports in the startup commands
2. **Database Connection**: Check DATABASE_URL in backend/.env
3. **Blockchain Connection**: Ensure Hardhat node is running
4. **Frontend Build Errors**: Run `npm install` in frontend directory
5. **Backend Import Errors**: Activate virtual environment and check dependencies

### follww these:
- Check the API documentation at `http://localhost:8000/docs`
- Review the README.md file for detailed information
- Check console logs for error messages
- Ensure all services are running on correct ports 
