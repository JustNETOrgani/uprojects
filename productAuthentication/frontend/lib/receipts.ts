import type { PipelineVerificationResult } from "@/lib/api"

const RECEIPTS_STORAGE_KEY = "prodauth:scan-receipts"

export function persistScanReceipt(
  receipt: NonNullable<PipelineVerificationResult["receipt"]>,
): boolean {
  try {
    const stored = localStorage.getItem(RECEIPTS_STORAGE_KEY)
    const receipts: unknown = stored ? JSON.parse(stored) : []
    if (!Array.isArray(receipts)) {
      throw new Error("Saved scan receipts are not a list")
    }

    const nextReceipts = receipts.filter(
      (item) =>
        typeof item !== "object" ||
        item === null ||
        !("entryHash" in item) ||
        item.entryHash !== receipt.entryHash,
    )
    nextReceipts.push(receipt)
    localStorage.setItem(RECEIPTS_STORAGE_KEY, JSON.stringify(nextReceipts))
    return true
  } catch (error) {
    console.error("Could not persist the signed scan receipt on this device.", error)
    return false
  }
}
