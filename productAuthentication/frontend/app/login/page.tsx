"use client"

import { useEffect, useState } from "react"
import { useRouter } from "next/navigation"
import { LoginForm } from "@/components/auth/login-form"
import { useAuth } from "@/contexts/auth-context"
import { ProfileCard } from "@/components/auth/profile-card"

export default function LoginPage() {
  const { isAuthenticated, isLoading, user } = useAuth()
  const router = useRouter()
  const [returnTo] = useState(() => {
    if (typeof window === "undefined") return "/profile"

    const requestedReturnTo = new URLSearchParams(window.location.search).get("returnTo")
    return requestedReturnTo?.startsWith("/") && !requestedReturnTo.startsWith("//")
      ? requestedReturnTo
      : "/profile"
  })

  useEffect(() => {
    if (!isLoading && isAuthenticated) {
      const role = user?.role.toLowerCase()
      router.push(
        returnTo === "/profile" && role === "admin"
          ? "/admin"
          : returnTo === "/profile" && role === "manufacturer"
            ? "/products"
            : returnTo,
      )
    }
  }, [isAuthenticated, isLoading, returnTo, router, user])

  // Show loading or login form based on auth state
  if (isLoading) {
    return (
      <div className="min-h-screen flex items-center justify-center bg-background">
        <div className="text-muted-foreground">Loading...</div>
      </div>
    )
  }

  // Only show login form if user is not authenticated
  if (!isAuthenticated) {
    return <LoginForm redirectTo={returnTo} />
  }

  // Return null while redirecting
  return <ProfileCard/>
}
