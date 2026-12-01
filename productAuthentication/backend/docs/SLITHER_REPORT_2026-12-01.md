# Slither static-analysis report

**Target:** `smart-contracts` Hardhat project  
**Tool:** Slither 0.11.6; crytic-compile 0.4.2  
**Compiler:** Solidity 0.8.24 (project Hardhat build)  
**Result:** 10 contracts analyzed with 102 detectors; 16 findings

## Findings

| Impact | Count | Scope |
|---|---:|---|
| High | 1 | OpenZeppelin dependency |
| Medium | 8 | OpenZeppelin dependency |
| Informational | 7 | OpenZeppelin dependency and pragma metadata |

Fifteen findings are dependency-only: one `incorrect-exp`, eight
`divide-before-multiply`, and five `assembly` results in OpenZeppelin sources,
plus the High-impact `solc-version` result. That compiler-version detector
flags OpenZeppelin's broad `^0.8.0` pragma because that range includes compiler
versions with known issues; it is not evidence that this project was built
with one of those versions. The actual contract source pins `0.8.24`, and its
Hardhat build metadata confirms compiler 0.8.24. The remaining Informational
finding is the pragma-range mismatch between the contract and imported
OpenZeppelin sources.

No Slither logic detector finding was attributed solely to the project's
contract source. This is a static-analysis result, not a proof of security;
it does not replace manual review, tests, or analysis of deployment/runtime
configuration.

## Reproduction

From `backend/smart-contracts`, with dependencies installed:

```powershell
slither . --json ..\docs\slither_report_20261201.json
```

Slither's JSON has `success: true` and `error: null`. The process returned
`-1` (displayed by Windows as unsigned `4294967295`) because the default
pedantic fail threshold exits nonzero when findings are present; this was not
a compilation or report-generation failure.

Full machine-readable findings: [slither_report_20261201.json](./slither_report_20261201.json)  
Captured Slither console output: [slither_report_20261201.txt](./slither_report_20261201.txt)
