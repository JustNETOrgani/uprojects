import type { Metadata } from "next"
import Link from "next/link"
import { Button } from "@/components/ui/button"

export const metadata: Metadata = {
  title: "Verification Receipts",
  description: "Verification outcomes are returned directly after a product scan.",
}

export default function VerificationResultPage() {
  return (
    <div className="container mx-auto max-w-xl py-12">
      <div className="space-y-4">
        <h1 className="text-2xl font-semibold">This verification history is no longer available</h1>
        <p className="text-muted-foreground">
          Product scans now return a signed receipt directly and publish scan-log commitments
          to IPFS/IPNS; legacy database verification records are not exposed by this app.
        </p>
        <Button asChild>
          <Link href="/verify">Verify a product</Link>
        </Button>
      </div>
    </div>
  )
}
