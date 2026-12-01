"use client"

import type React from "react"

import { useState } from "react"
import { useRouter } from "next/navigation"
import Link from "next/link"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card"
import { Alert, AlertDescription } from "@/components/ui/alert"
import { useAuth } from "@/contexts/auth-context"

interface LoginFormProps {
  redirectTo?: string
  requiredRole?: "admin" | "manufacturer"
  walletOnly?: boolean
}

export function LoginForm({
  redirectTo = "/profile",
  requiredRole,
  walletOnly = false,
}: LoginFormProps) {
  const [formData, setFormData] = useState({
    username: "",
    password: "",
  })
  const [error, setError] = useState("")
  const [isLoading, setIsLoading] = useState(false)
  const [isConnectingWallet, setIsConnectingWallet] = useState(false)

  const { login, loginWithWallet, logout } = useAuth()
  const router = useRouter()

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault()
    setError("")
    setIsLoading(true)

    try {
      await login(formData)
      router.push(redirectTo)
    } catch (err) {
      setError(err instanceof Error ? err.message : "Sign-in failed. Please try again.")
    } finally {
      setIsLoading(false)
    }
  }

  const handleWalletSignIn = async () => {
    setIsConnectingWallet(true)
    setError("")

    try {
      const user = await loginWithWallet()
      const role = user.role.toLowerCase()
      if (requiredRole && role !== requiredRole && !(requiredRole === "admin" && role === "certifier")) {
        logout()
        throw new Error(
          requiredRole === "admin"
            ? "This wallet is not an authorized certifier."
            : "This wallet is not an active registered manufacturer.",
        )
      }
      router.push(
        redirectTo === "/profile"
          ? ["admin", "certifier"].includes(role)
            ? "/admin"
            : "/products"
          : redirectTo,
      )
    } catch (err) {
      setError(err instanceof Error ? err.message : "MetaMask connection failed.")
    } finally {
      setIsConnectingWallet(false)
    }
  }

  return (
    <div className="min-h-screen flex items-center justify-center bg-background p-4">
      <Card className="w-full max-w-md shadow-lg">
        <CardHeader className="space-y-2 text-center">
          <CardTitle className="text-2xl font-sans font-semibold text-foreground">Login to Your Account</CardTitle>
          <CardDescription className="text-muted-foreground font-serif">
            {walletOnly
              ? "Sign a one-time message with the deployer/certifier wallet."
              : "Sign in with your account or a registered blockchain wallet."}
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-6">
          {error && (
            <Alert variant="destructive">
              <AlertDescription>{error}</AlertDescription>
            </Alert>
          )}

          {!walletOnly && <form onSubmit={handleSubmit} className="space-y-4">
            <div className="space-y-2">
              <Label htmlFor="username" className="text-sm font-medium text-foreground">
                Email or Username
              </Label>
              <Input
                id="username"
                type="text"
                value={formData.username}
                onChange={(e) => setFormData((prev) => ({ ...prev, username: e.target.value }))}
                placeholder="Enter your email or username"
                required
                className="bg-input border-border focus:ring-ring"
              />
            </div>

            <div className="space-y-2">
              <Label htmlFor="password" className="text-sm font-medium text-foreground">
                Password
              </Label>
              <Input
                id="password"
                type="password"
                value={formData.password}
                onChange={(e) => setFormData((prev) => ({ ...prev, password: e.target.value }))}
                placeholder="Enter your password"
                required
                className="bg-input border-border focus:ring-ring"
              />
            </div>

            <Button
              type="submit"
              className="w-full bg-primary text-primary-foreground hover:bg-primary/90 font-medium"
              disabled={isLoading}
            >
              {isLoading ? "Signing in..." : "Sign In"}
            </Button>
          </form>}

          {!walletOnly && <div className="relative">
            <div className="absolute inset-0 flex items-center">
              <span className="w-full border-t border-border" />
            </div>
            <div className="relative flex justify-center text-xs uppercase">
              <span className="bg-card px-2 text-muted-foreground">Or continue with</span>
            </div>
          </div>}

          <Button
            type="button"
            variant="outline"
            className="w-full bg-accent text-accent-foreground hover:bg-accent/90 border-accent font-medium"
            onClick={handleWalletSignIn}
            disabled={isConnectingWallet}
          >
            {isConnectingWallet ? "Verifying wallet..." : "Sign in with MetaMask"}
          </Button>

          {!walletOnly && <div className="text-center text-sm text-muted-foreground">
            Don't have an account?{" "}
            <Link href="/register" className="text-accent hover:text-accent/80 font-medium">
              Sign up
            </Link>
          </div>}
        </CardContent>
      </Card>
    </div>
  )
}
