"use client"

import { useState } from "react"
import Link from "next/link"
import { useAuth } from "@/contexts/auth-context"
import { apiClient } from "@/lib/api"
import { metaMaskService } from "@/lib/metamask"
import { Alert, AlertDescription } from "@/components/ui/alert"
import { Button } from "@/components/ui/button"
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"

type ManufacturerAction = "register" | "suspend" | "revoke"

export default function AdminDashboard() {
  const { user } = useAuth()
  const [address, setAddress] = useState("")
  const [certificate, setCertificate] = useState<File | null>(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState("")
  const [success, setSuccess] = useState("")

  const manageManufacturer = async (action: ManufacturerAction) => {
    setError("")
    setSuccess("")
    if (!/^0x[a-fA-F0-9]{40}$/.test(address)) {
      setError("Enter a valid manufacturer wallet address.")
      return
    }
    if (action === "register") {
      if (!certificate || (certificate.type !== "application/pdf" && !certificate.type.startsWith("image/"))) {
        setError("Select a PDF or image certificate for registration.")
        return
      }
      if (certificate.size === 0) {
        setError("The certificate file is empty. Select a non-empty PDF or image.")
        return
      }
    }
    setLoading(true)
    try {
      let certHash: string | undefined
      if (action === "register" && certificate) {
        if (!window.crypto?.subtle) {
          throw new Error("Certificate hashing requires a secure connection (HTTPS or localhost).")
        }
        const digest = await window.crypto.subtle.digest("SHA-256", await certificate.arrayBuffer())
        certHash = `0x${Array.from(new Uint8Array(digest), (byte) => byte.toString(16).padStart(2, "0")).join("")}`
        if (/^0x0{64}$/.test(certHash)) {
          throw new Error("The certificate hash is invalid. Select a different certificate.")
        }
      }
      const transaction = await apiClient.prepareManufacturerTransaction(
        action,
        address,
        certHash,
      )
      const hash = await metaMaskService.sendTransaction(
        transaction.from,
        transaction.to,
        transaction.data,
        transaction.chainId,
      )
      await metaMaskService.waitForTransaction(hash)
      setSuccess(`Manufacturer ${action} transaction confirmed: ${hash}`)
    } catch (err) {
      setError(err instanceof Error ? err.message : "Manufacturer transaction failed.")
    } finally {
      setLoading(false)
    }
  }

  if (!user || !["admin", "certifier"].includes(user.role.toLowerCase())) {
    return (
      <Card>
        <CardHeader><CardTitle>Certifier access required</CardTitle></CardHeader>
        <CardContent>
          <Link className="text-primary underline" href="/admin/sign-in">Sign in with the certifier wallet</Link>
        </CardContent>
      </Card>
    )
  }

  return (
    <div className="mx-auto max-w-2xl space-y-6">
      <div>
        <h1 className="text-3xl font-semibold">Manufacturer Administration</h1>
        <p className="text-muted-foreground">Signed in as certifier {user.wallet_address}</p>
      </div>
      <Card>
        <CardHeader>
          <CardTitle>Manage a manufacturer</CardTitle>
          <CardDescription>
            Register or reactivate with a certificate file, suspend, or permanently revoke a wallet.
            Each action requires a transaction signed by the certifier in MetaMask.
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-4">
          <div className="space-y-2">
            <Label htmlFor="manufacturer-address">Manufacturer wallet address</Label>
            <Input id="manufacturer-address" placeholder="0x..." value={address} disabled={loading} onChange={(event) => setAddress(event.target.value)} />
          </div>
          <div className="space-y-2">
            <Label htmlFor="certificate-file">Certificate file (PDF or image; required for registration)</Label>
            <Input id="certificate-file" type="file" accept="application/pdf,image/*" disabled={loading} onChange={(event) => setCertificate(event.target.files?.[0] ?? null)} />
            <p className="text-sm text-muted-foreground">The file is hashed locally with SHA-256 and is not uploaded. Its hash is public on-chain; keep the original file safe.</p>
          </div>
          {error && <Alert variant="destructive"><AlertDescription>{error}</AlertDescription></Alert>}
          {success && <Alert><AlertDescription className="break-all">{success}</AlertDescription></Alert>}
          <div className="flex flex-wrap gap-2">
            <Button disabled={loading} onClick={() => void manageManufacturer("register")}>Register / Reactivate</Button>
            <Button disabled={loading} variant="outline" onClick={() => void manageManufacturer("suspend")}>Suspend</Button>
            <Button disabled={loading} variant="destructive" onClick={() => void manageManufacturer("revoke")}>Revoke permanently</Button>
          </div>
          {loading && <p className="text-sm text-muted-foreground">Approve the transaction in MetaMask and wait for confirmation.</p>}
        </CardContent>
      </Card>
    </div>
  )
}
