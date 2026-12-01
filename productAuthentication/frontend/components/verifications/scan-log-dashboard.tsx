"use client"

import { useCallback, useEffect, useState } from "react"
import Link from "next/link"
import { AlertTriangle, ExternalLink, RefreshCw, ShieldCheck } from "lucide-react"
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert"
import { Button } from "@/components/ui/button"
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card"
import { apiClient, type PublishedLogHead } from "@/lib/api"

export default function ScanLogDashboard() {
  const [head, setHead] = useState<PublishedLogHead | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [loading, setLoading] = useState(true)

  const loadHead = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      setHead(await apiClient.getPublishedLogHead())
    } catch (reason) {
      setHead(null)
      setError(reason instanceof Error ? reason.message : "Could not load the scan-log head")
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    void loadHead()
  }, [loadHead])

  const ipnsUrl = head?.ipnsName
    ? `https://ipfs.io/ipns/${encodeURIComponent(head.ipnsName)}`
    : null

  return (
    <div className="mx-auto max-w-4xl space-y-6">
      <div className="flex flex-col gap-4 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <h1 className="text-3xl font-bold">Scan-log transparency</h1>
          <p className="text-muted-foreground">
            Inspect the latest IPFS/IPNS publication for verification receipts.
          </p>
        </div>
        <div className="flex gap-2">
          <Button variant="outline" onClick={() => void loadHead()} disabled={loading}>
            <RefreshCw className={`mr-2 h-4 w-4 ${loading ? "animate-spin" : ""}`} />
            Refresh
          </Button>
          <Link href="/verifications/scan">
            <Button>Scan a product</Button>
          </Link>
        </div>
      </div>

      {error && (
        <Alert variant="destructive">
          <AlertTriangle />
          <AlertTitle>Transparency endpoint unavailable</AlertTitle>
          <AlertDescription>{error}</AlertDescription>
        </Alert>
      )}

      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2">
            <ShieldCheck className="h-5 w-5" />
            Latest published head
          </CardTitle>
          <CardDescription>
            This is the head reported by the backend. Run the independent monitor to verify
            the signature, IPNS pointer, and published hash chain.
          </CardDescription>
        </CardHeader>
        <CardContent>
          {loading && !head ? (
            <p className="text-sm text-muted-foreground">Loading publication state...</p>
          ) : head ? (
            <dl className="grid gap-4 sm:grid-cols-2">
              <div>
                <dt className="text-sm text-muted-foreground">Published status</dt>
                <dd className="font-medium">
                  {head.indexCid ? `Head ${head.headId}` : "No publication yet"}
                </dd>
              </div>
              <div>
                <dt className="text-sm text-muted-foreground">Operator</dt>
                <dd className="break-all font-mono text-sm">{head.operator}</dd>
              </div>
              <div>
                <dt className="text-sm text-muted-foreground">Head hash</dt>
                <dd className="break-all font-mono text-sm">{head.headHash}</dd>
              </div>
              <div>
                <dt className="text-sm text-muted-foreground">IPFS index CID</dt>
                <dd className="break-all font-mono text-sm">{head.indexCid ?? "Not published"}</dd>
              </div>
              <div>
                <dt className="text-sm text-muted-foreground">IPNS name</dt>
                <dd className="break-all font-mono text-sm">{head.ipnsName ?? "Not configured"}</dd>
              </div>
              <div>
                <dt className="text-sm text-muted-foreground">Published at</dt>
                <dd className="font-medium">
                  {head.publishedAt
                    ? new Date(head.publishedAt * 1000).toLocaleString()
                    : "Not published"}
                </dd>
              </div>
              {ipnsUrl && (
                <div className="sm:col-span-2">
                  <a
                    className="inline-flex items-center gap-2 text-sm text-primary underline"
                    href={ipnsUrl}
                    target="_blank"
                    rel="noreferrer"
                  >
                    Open the public IPNS index <ExternalLink className="h-4 w-4" />
                  </a>
                </div>
              )}
            </dl>
          ) : (
            <p className="text-sm text-muted-foreground">
              Publication details are not available.
            </p>
          )}
        </CardContent>
      </Card>
    </div>
  )
}
