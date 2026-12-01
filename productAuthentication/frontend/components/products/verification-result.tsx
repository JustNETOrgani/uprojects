"use client"

import type { PipelineVerificationResult } from "@/lib/api"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card"
import { CheckCircle, Copy, Download, ShieldAlert, XCircle } from "lucide-react"

interface VerificationResultProps {
  result: PipelineVerificationResult
}

function exportReceipt(receipt: PipelineVerificationResult["receipt"]) {
  if (!receipt) return
  const url = URL.createObjectURL(
    new Blob([JSON.stringify(receipt, null, 2)], { type: "application/json" }),
  )
  const anchor = document.createElement("a")
  anchor.href = url
  anchor.download = `prodauth-scan-receipt-${receipt.entryId}.json`
  anchor.click()
  URL.revokeObjectURL(url)
}

export function VerificationResultDisplay({ result }: VerificationResultProps) {
  const authentic = result.result === "Authentic" || result.result === "RecordValid"
  const suspicious = result.result === "Suspicious"
  const inconclusive = result.result === "Inconclusive"
  const StatusIcon = authentic ? CheckCircle : suspicious || inconclusive ? ShieldAlert : XCircle

  return (
    <div className="space-y-6">
      <Card className={`border-2 ${authentic ? "border-primary bg-primary/5" : inconclusive ? "border-muted bg-muted/20" : "border-destructive bg-destructive/5"}`}>
        <CardHeader>
          <CardTitle className="flex items-center gap-3">
            <StatusIcon className="h-6 w-6" />
            <div>
              <div className="text-xl">{result.result}</div>
              <div className="text-sm font-normal text-muted-foreground">
                {inconclusive
                  ? "Could not verify right now, please try again."
                  : result.result === "RecordValid"
                    ? "Record check only: the on-chain record is valid. Not an authenticity verdict."
                    : "Deterministic authenticity risk assessment"}
              </div>
            </div>
          </CardTitle>
        </CardHeader>
        <CardContent className="space-y-3">
          <Badge variant={authentic ? "default" : suspicious || inconclusive ? "secondary" : "destructive"}>
            {result.result}
          </Badge>
          {result.score !== null && <div>
            <p className="text-sm text-muted-foreground">Risk index (not a probability)</p>
            <p className="text-2xl font-semibold">{Math.round(result.score * 100)} / 100</p>
          </div>}
          {inconclusive && result.retryAfterSeconds && (
            <p className="text-sm text-muted-foreground">Try again in {result.retryAfterSeconds} seconds.</p>
          )}
        </CardContent>
      </Card>

      {result.product && (
        <Card>
          <CardHeader><CardTitle>Public Product Information</CardTitle></CardHeader>
          <CardContent className="grid gap-3 sm:grid-cols-2">
            <p><span className="font-medium">Name:</span> {result.product.productName ?? "Unavailable"}</p>
            <p><span className="font-medium">Category:</span> {result.product.category ?? "Unavailable"}</p>
            <p><span className="font-medium">Batch:</span> {result.product.batchNumber ?? "Unavailable"}</p>
            <p><span className="font-medium">Manufactured:</span> {String(result.product.manufacturingDate ?? "Unavailable")}</p>
          </CardContent>
        </Card>
      )}

      {result.reasons.length > 0 && (
        <Card>
          <CardHeader><CardTitle>Detection Reasons</CardTitle></CardHeader>
          <CardContent>
            <ul className="list-disc space-y-1 pl-5">
              {result.reasons.map((reason) => <li key={reason}>{reason}</li>)}
            </ul>
          </CardContent>
        </Card>
      )}

      {result.receipt && (
        <Card>
          <CardHeader><CardTitle>Signed Scan Receipt</CardTitle></CardHeader>
          <CardContent className="flex flex-wrap items-center justify-between gap-3">
            <div>
              <p>Receipt entry: <span className="font-mono">{result.receipt.entryId}</span></p>
              <p className="text-sm text-muted-foreground">
                {result.receipt.isFirst ? "First recorded scan" : "Subsequent scan"}
              </p>
            </div>
            <div className="flex gap-2">
              <Button variant="outline" onClick={() => void navigator.clipboard.writeText(JSON.stringify(result.receipt))}>
                <Copy className="mr-2 h-4 w-4" /> Copy
              </Button>
              <Button onClick={() => exportReceipt(result.receipt)}>
                <Download className="mr-2 h-4 w-4" /> Export receipt
              </Button>
            </div>
          </CardContent>
        </Card>
      )}
    </div>
  )
}
