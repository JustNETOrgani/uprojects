"use client"

import type { PipelineVerificationResult } from "@/lib/api"
import { VerificationResultDisplay } from "@/components/products/verification-result"

interface Props {
  result: PipelineVerificationResult
  onClose?: () => void
}

export default function PipelineVerificationResultCard({ result, onClose }: Props) {
  return (
    <div className="space-y-4">
      <VerificationResultDisplay result={result} />
      {onClose && (
        <div className="text-center">
          <button onClick={onClose} className="font-medium text-primary hover:text-primary/80">
            Scan another product
          </button>
        </div>
      )}
    </div>
  )
}
