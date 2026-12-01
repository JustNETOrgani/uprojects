"use client"

import { useState } from "react"
import { AlertTriangle, Search } from "lucide-react"
import { Alert, AlertDescription } from "@/components/ui/alert"
import { Button } from "@/components/ui/button"
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card"
import { Textarea } from "@/components/ui/textarea"
import PipelineVerificationResultCard from "@/components/verifications/pipeline-verification-result"
import { apiClient, type PipelineVerificationResult } from "@/lib/api"
import { getDeviceCoordinates } from "@/lib/geolocation"
import { persistScanReceipt } from "@/lib/receipts"
import { parseLabelCodes } from "@/lib/qr-codes"

export default function CounterfeitAnalysisComponent() {
  const [qrData, setQrData] = useState("")
  const [result, setResult] = useState<PipelineVerificationResult | null>(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState("")

  const handleAnalyze = async () => {
    if (!qrData.trim()) {
      setError("QR code data is required")
      return
    }

    try {
      setLoading(true)
      setError("")
      const location = await getDeviceCoordinates()
      const verification = await apiClient.verifyProduct({
        ...parseLabelCodes(qrData),
        verifier: "anonymous",
        ...location,
      })

      setResult(verification)
      if (verification.receipt && !persistScanReceipt(verification.receipt)) {
        setError("Verification completed, but the signed receipt could not be saved on this device. Export it now.")
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Verification failed")
      setResult(null)
    } finally {
      setLoading(false)
    }
  }

  return (
    <div className="mx-auto max-w-4xl space-y-6">
      <div>
        <h1 className="text-3xl font-bold text-foreground">Product Verification</h1>
        <p className="text-muted-foreground">
          Verify a product using its QR payload. Your device location is attached automatically when available.
        </p>
      </div>

      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2">
            <Search className="h-5 w-5" />
            Verify QR Code
          </CardTitle>
          <CardDescription>Scan or paste the complete QR payload to check the product.</CardDescription>
        </CardHeader>
        <CardContent className="space-y-4">
          <Textarea
            aria-label="QR code data"
            placeholder="Paste QR code data"
            value={qrData}
            onChange={(event) => setQrData(event.target.value)}
            rows={5}
          />

          {error && (
            <Alert variant="destructive">
              <AlertTriangle className="h-4 w-4" />
              <AlertDescription>{error}</AlertDescription>
            </Alert>
          )}

          <Button onClick={handleAnalyze} disabled={loading || !qrData.trim()}>
            {loading ? "Verifying..." : "Verify Product"}
          </Button>
        </CardContent>
      </Card>

      {result && <PipelineVerificationResultCard result={result} onClose={() => setResult(null)} />}
    </div>
  )
}
