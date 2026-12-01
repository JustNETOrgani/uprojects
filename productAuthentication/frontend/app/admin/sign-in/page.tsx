"use client"

import { LoginForm } from "@/components/auth/login-form"

export default function AdminSignInPage() {
  return (
    <LoginForm
      redirectTo="/admin"
      requiredRole="admin"
      walletOnly
    />
  )
}
