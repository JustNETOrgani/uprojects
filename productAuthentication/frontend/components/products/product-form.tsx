"use client"

import { useEffect, useRef, useState } from "react"
import { useRouter } from "next/navigation"
import { useForm } from "react-hook-form"
import { zodResolver } from "@hookform/resolvers/zod"
import { z } from "zod"
import {
  ApiError,
  apiClient,
  ProductCategory,
  type PreparedProductRegistration,
  type RegisteredProduct,
} from "@/lib/api"
import { metaMaskService } from "@/lib/metamask"
import { useAuth } from "@/contexts/auth-context"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Textarea } from "@/components/ui/textarea"
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select"
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card"
import { Form, FormControl, FormDescription, FormField, FormItem, FormLabel, FormMessage } from "@/components/ui/form"
import { CalendarIcon, Package, ArrowLeft } from "lucide-react"
import { Calendar } from "@/components/ui/calendar"
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog"
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover"
import { format } from "date-fns"
import { cn } from "@/lib/utils"
import { toast } from "@/hooks/use-toast"

const productFormSchema = z.object({
  product_name: z.string().min(1, "Product name is required").max(100, "Product name must be less than 100 characters"),
  product_description: z.string().max(500, "Description must be less than 500 characters").optional(),
  manufacturing_date: z.date({
    required_error: "Manufacturing date is required",
  }),
  batch_number: z.string().min(1, "Batch number is required").max(50, "Batch number must be less than 50 characters"),
  category: z.nativeEnum(ProductCategory, {
    required_error: "Please select a category",
  }),
})

type ProductFormValues = z.infer<typeof productFormSchema>
const PENDING_REGISTRATION_STORAGE_KEY = "pending_product_registration"

interface PendingRegistration {
  prepId: string
  typedData: PreparedProductRegistration["typedData"]
  manufacturer: string
  signature: string | null
  transactionHash?: string
}

function isPendingRegistration(value: unknown): value is PendingRegistration {
  if (typeof value !== "object" || value === null) {
    return false
  }

  const pending = value as Partial<PendingRegistration>
  return (
    typeof pending.prepId === "string" &&
    typeof pending.manufacturer === "string" &&
    (pending.signature === null || typeof pending.signature === "string") &&
    (pending.transactionHash === undefined || /^0x[a-fA-F0-9]{64}$/.test(pending.transactionHash)) &&
    typeof pending.typedData === "object" &&
    pending.typedData !== null &&
    typeof pending.typedData.domain.chainId === "number"
  )
}

interface ProductFormProps {
  onSuccess?: () => void
  onCancel?: () => void
}

export function ProductForm({ onSuccess, onCancel }: ProductFormProps) {
  const router = useRouter()
  const { user, logout } = useAuth()
  const [isSubmitting, setIsSubmitting] = useState(false)
  const [issuedCodes, setIssuedCodes] = useState<RegisteredProduct | null>(null)
  const submittingRef = useRef(false)
  const [pendingRegistration, setPendingRegistration] = useState<PendingRegistration | null>(null)
  const pendingRegistrationRef = useRef<PendingRegistration | null>(null)
  const [registrationError, setRegistrationError] = useState<string | null>(null)
  const [registrationActionLabel, setRegistrationActionLabel] = useState<string | null>(null)

  useEffect(() => {
    const storedRegistration = sessionStorage.getItem(PENDING_REGISTRATION_STORAGE_KEY)
    if (!storedRegistration) return

    try {
      const parsed: unknown = JSON.parse(storedRegistration)
      if (!isPendingRegistration(parsed)) {
        throw new Error("Saved product registration data is invalid")
      }
      pendingRegistrationRef.current = parsed
      setPendingRegistration(parsed)
    } catch (error) {
      sessionStorage.removeItem(PENDING_REGISTRATION_STORAGE_KEY)
      toast({
        title: "Could not restore pending registration",
        description: error instanceof Error ? error.message : "Saved registration data is invalid.",
        variant: "destructive",
      })
    }
  }, [])

  const savePendingRegistration = (pending: PendingRegistration) => {
    sessionStorage.setItem(PENDING_REGISTRATION_STORAGE_KEY, JSON.stringify(pending))
    pendingRegistrationRef.current = pending
    setPendingRegistration(pending)
    setRegistrationError(null)
  }

  const clearPendingRegistration = () => {
    sessionStorage.removeItem(PENDING_REGISTRATION_STORAGE_KEY)
    pendingRegistrationRef.current = null
    setPendingRegistration(null)
    setRegistrationError(null)
    setRegistrationActionLabel(null)
  }

  const discardInvalidPendingRegistration = (error: unknown): string | null => {
    if (!(error instanceof ApiError)) {
      return null
    }

    const normalizedMessage = error.message.toLowerCase()
    const preparationExpired =
      error.status === 400 &&
      normalizedMessage.includes("registration preparation is missing or expired")
    const registrationNotOnCurrentChain =
      error.status === 409 &&
      normalizedMessage.includes(
        "current blockchain does not contain this exact registration",
      )

    if (!preparationExpired && !registrationNotOnCurrentChain) {
      return null
    }

    if (pendingRegistrationRef.current?.transactionHash) {
      return "The transaction was sent, but its saved registration is unavailable. Do not send it again; contact the operator for recovery."
    }
    clearPendingRegistration()
    return "The pending registration is no longer valid. Re-enter the product details and register it again."
  }

  const redirectToLoginIfUnauthorized = (error: unknown): boolean => {
    if (
      typeof error !== "object" ||
      error === null ||
      !("status" in error) ||
      error.status !== 401
    ) {
      return false
    }

    logout()
    toast({
      title: "Session expired",
      description: "Sign in again to continue registering your saved product. It will not be created again.",
      variant: "destructive",
    })
    router.push(`/login?returnTo=${encodeURIComponent("/products/create")}`)
    return true
  }

  const proceedAfterRegistration = () => {
    setIssuedCodes(null)
    if (onSuccess) {
      onSuccess()
    } else {
      router.push("/products")
    }
  }

  const finishSuccessfully = (product: RegisteredProduct) => {
    clearPendingRegistration()
    toast({
      title: "Success",
      description: `Product "${product.product_name}" was registered on the blockchain.`,
    })

    // The secret code is shown once: the backend does not keep it.
    setIssuedCodes(product)
  }

  const form = useForm<ProductFormValues>({
    resolver: zodResolver(productFormSchema),
    defaultValues: {
      product_name: "",
      product_description: "",
      batch_number: "",
      manufacturing_date: new Date(),
    },
  })

  const onSubmit = async (values: ProductFormValues) => {
    if (submittingRef.current) return
    submittingRef.current = true
    try {
      setIsSubmitting(true)
      if (!user?.wallet_address) {
        throw new Error("Connect a manufacturer wallet before creating a product.")
      }

      const connectedWallet = await metaMaskService.connectWallet()
      if (connectedWallet.address.toLowerCase() !== user.wallet_address.toLowerCase()) {
        throw new Error(
          `Select manufacturer wallet ${user.wallet_address} in MetaMask before creating this product.`,
        )
      }

      const prepared = await apiClient.prepareProductRegistration({
        public: {
          productName: values.product_name,
          category: values.category,
          batchNumber: values.batch_number,
          manufacturingDate: format(values.manufacturing_date, "yyyy-MM-dd"),
        },
        confidential: values.product_description
          ? { productDescription: values.product_description }
          : {},
        batchSize: 1,
      })
      const pending: PendingRegistration = {
        prepId: prepared.prepId,
        typedData: prepared.typedData,
        manufacturer: connectedWallet.address,
        signature: null,
      }
      savePendingRegistration(pending)
      await signAndSubmitRegistration(pending)
    } catch (error) {
      if (redirectToLoginIfUnauthorized(error)) return
      const staleRegistrationMessage = discardInvalidPendingRegistration(error)
      const message =
        staleRegistrationMessage ??
        (error instanceof Error ? error.message : "Product registration failed.")
      setRegistrationError(message)
      toast({
        title: "Product registration failed",
        description: message,
        variant: "destructive",
      })
    } finally {
      submittingRef.current = false
      setIsSubmitting(false)
      setRegistrationActionLabel(null)
    }
  }

  const signAndSubmitRegistration = async (pending: PendingRegistration) => {
    if (!user?.wallet_address) {
      throw new Error("Sign in with the manufacturer account to finish registration.")
    }

    let signed = pending
    if (!signed.signature) {
      setRegistrationActionLabel("Step 1 of 2: sign the product data in MetaMask...")
      const signature = await metaMaskService.signTypedData(
        pending.manufacturer,
        pending.typedData,
      )
      signed = { ...pending, signature }
      savePendingRegistration(signed)
    }

    if (!signed.transactionHash) {
      setRegistrationActionLabel("Preparing the manufacturer transaction...")
      const transaction = await apiClient.prepareProductRegistrationTransaction(
        signed.prepId, signed.signature!,
      )
      setRegistrationActionLabel("Step 2 of 2: confirm the transaction in MetaMask...")
      const transactionHash = await metaMaskService.sendTransaction(
        transaction.from, transaction.to, transaction.data, transaction.chainId,
      )
      signed = { ...signed, transactionHash }
      savePendingRegistration(signed)
    }
    setRegistrationActionLabel("Waiting for blockchain confirmation...")
    await metaMaskService.waitForTransaction(signed.transactionHash!)
    setRegistrationActionLabel("Saving the registered product...")
    const registeredProduct = await apiClient.submitProductRegistration(
      signed.prepId, signed.signature!, signed.transactionHash!,
    )
    finishSuccessfully(registeredProduct)
  }

  const retryBlockchainRegistration = async () => {
    if (!pendingRegistration || submittingRef.current) return

    submittingRef.current = true
    setIsSubmitting(true)
    setRegistrationError(null)
    try {
      await signAndSubmitRegistration(pendingRegistration)
    } catch (error) {
      if (redirectToLoginIfUnauthorized(error)) return
      const staleRegistrationMessage = discardInvalidPendingRegistration(error)
      const message =
        staleRegistrationMessage ??
        (error instanceof Error ? error.message : "Please try again.")
      setRegistrationError(message)
      toast({
        title: "Blockchain registration failed",
        description: message,
        variant: "destructive",
      })
    } finally {
      submittingRef.current = false
      setIsSubmitting(false)
      setRegistrationActionLabel(null)
    }
  }

  const handleCancel = () => {
    if (onCancel) {
      onCancel()
    } else {
      router.back()
    }
  }

  const categoryOptions = [
    { value: ProductCategory.ELECTRONICS, label: "Electronics" },
    { value: ProductCategory.CLOTHING, label: "Clothing" },
    { value: ProductCategory.FOOD, label: "Food" },
    { value: ProductCategory.MEDICINE, label: "Medicine" },
    { value: ProductCategory.AUTOMOTIVE, label: "Automotive" },
    { value: ProductCategory.OTHER, label: "Other" },
  ]

  return (
    <div className="max-w-2xl mx-auto space-y-6">
      {/* Header */}
      <div className="flex items-center gap-4">
        <Button variant="ghost" size="sm" onClick={handleCancel} className="p-2">
          <ArrowLeft className="h-4 w-4" />
        </Button>
        <div>
          <h1 className="text-3xl font-bold text-foreground">Create New Product</h1>
          <p className="text-muted-foreground">Add a new product to your inventory with blockchain verification</p>
        </div>
      </div>

      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2">
            <Package className="h-5 w-5 text-primary" />
            Product Information
          </CardTitle>
        </CardHeader>
        <CardContent>
          <Form {...form}>
            <form onSubmit={form.handleSubmit(onSubmit)} className="space-y-6">
              {/* Product Name */}
              <FormField
                control={form.control}
                name="product_name"
                render={({ field }) => (
                  <FormItem>
                    <FormLabel>Product Name *</FormLabel>
                    <FormControl>
                      <Input placeholder="Enter product name" {...field} />
                    </FormControl>
                    <FormDescription>A clear, descriptive name for your product</FormDescription>
                    <FormMessage />
                  </FormItem>
                )}
              />

              {/* Product Description */}
              <FormField
                control={form.control}
                name="product_description"
                render={({ field }) => (
                  <FormItem>
                    <FormLabel>Product Description</FormLabel>
                    <FormControl>
                      <Textarea placeholder="Describe your product (optional)" className="min-h-[100px]" {...field} />
                    </FormControl>
                    <FormDescription>Additional details about the product, materials, features, etc.</FormDescription>
                    <FormMessage />
                  </FormItem>
                )}
              />

              <div className="grid grid-cols-1 md:grid-cols-2 gap-6">
                {/* Batch Number */}
                <FormField
                  control={form.control}
                  name="batch_number"
                  render={({ field }) => (
                    <FormItem>
                      <FormLabel>Batch Number *</FormLabel>
                      <FormControl>
                        <Input placeholder="e.g., BATCH-2024-001" {...field} />
                      </FormControl>
                      <FormDescription>Unique identifier for this production batch</FormDescription>
                      <FormMessage />
                    </FormItem>
                  )}
                />

                {/* Category */}
                <FormField
                  control={form.control}
                  name="category"
                  render={({ field }) => (
                    <FormItem>
                      <FormLabel>Category *</FormLabel>
                      <Select onValueChange={field.onChange} defaultValue={field.value}>
                        <FormControl>
                          <SelectTrigger>
                            <SelectValue placeholder="Select a category" />
                          </SelectTrigger>
                        </FormControl>
                        <SelectContent>
                          {categoryOptions.map((option) => (
                            <SelectItem key={option.value} value={option.value}>
                              {option.label}
                            </SelectItem>
                          ))}
                        </SelectContent>
                      </Select>
                      <FormDescription>Product category for organization and filtering</FormDescription>
                      <FormMessage />
                    </FormItem>
                  )}
                />
              </div>

              {/* Manufacturing Date */}
              <FormField
                control={form.control}
                name="manufacturing_date"
                render={({ field }) => (
                  <FormItem className="flex flex-col">
                    <FormLabel>Manufacturing Date *</FormLabel>
                    <Popover>
                      <PopoverTrigger asChild>
                        <FormControl>
                          <Button
                            variant="outline"
                            className={cn("w-full pl-3 text-left font-normal", !field.value && "text-muted-foreground")}
                          >
                            {field.value ? format(field.value, "PPP") : <span>Pick a date</span>}
                            <CalendarIcon className="ml-auto h-4 w-4 opacity-50" />
                          </Button>
                        </FormControl>
                      </PopoverTrigger>
                      <PopoverContent className="w-auto p-0" align="start">
                        <Calendar
                          mode="single"
                          selected={field.value}
                          onSelect={field.onChange}
                          disabled={(date) => date > new Date() || date < new Date("1900-01-01")}
                          initialFocus
                        />
                      </PopoverContent>
                    </Popover>
                    <FormDescription>When this product was manufactured</FormDescription>
                    <FormMessage />
                  </FormItem>
                )}
              />

              {/* Form Actions */}
              {pendingRegistration && (
                <p className="text-sm text-muted-foreground" role="status">
                  {isSubmitting && registrationActionLabel
                    ? registrationActionLabel
                    : pendingRegistration.transactionHash
                      ? "The transaction was sent. Retry to confirm it and save the product; discarding may lose its QR code."
                    : pendingRegistration.signature
                      ? "This registration is signed and ready to submit or retry; it will not create a duplicate product."
                      : "Registration is prepared. Sign it with the manufacturer wallet to continue."}
                </p>
              )}
              {registrationError && (
                <p className="text-sm text-destructive" role="alert">
                  {registrationError}
                </p>
              )}
              <div className="flex flex-col sm:flex-row gap-3 pt-6">
                {pendingRegistration && (
                  <>
                    <Button
                      type="button"
                      variant="outline"
                      onClick={retryBlockchainRegistration}
                      disabled={isSubmitting}
                      className="flex-1 sm:flex-none"
                    >
                      {isSubmitting
                        ? registrationActionLabel ?? "Working..."
                        : pendingRegistration.signature
                          ? "Retry Registration"
                          : "Sign EIP-712 Registration"}
                    </Button>
                    <Button
                      type="button"
                      variant="outline"
                      onClick={clearPendingRegistration}
                      disabled={isSubmitting}
                      className="flex-1 sm:flex-none"
                    >
                      Discard Pending Registration
                    </Button>
                  </>
                )}
                <Button
                  type="submit"
                  disabled={isSubmitting || pendingRegistration !== null}
                  className="bg-primary hover:bg-primary/90 flex-1 sm:flex-none"
                >
                  {isSubmitting ? (
                    <>
                      <div className="animate-spin rounded-full h-4 w-4 border-b-2 border-white mr-2" />
                      {pendingRegistration && registrationActionLabel
                        ? registrationActionLabel
                        : "Preparing Registration..."}
                    </>
                  ) : (
                    <>
                      <Package className="h-4 w-4 mr-2" />
                      Create & Register Product
                    </>
                  )}
                </Button>
                <Button
                  type="button"
                  variant="outline"
                  onClick={handleCancel}
                  disabled={isSubmitting}
                  className="flex-1 sm:flex-none bg-transparent"
                >
                  Cancel
                </Button>
              </div>
            </form>
          </Form>
        </CardContent>
      </Card>

      {/* Info Card */}
      <Card className="bg-muted/50">
        <CardContent className="pt-6">
          <div className="flex items-start gap-3">
            <div className="w-2 h-2 rounded-full bg-primary mt-2 flex-shrink-0" />
            <div className="space-y-1">
              <p className="text-sm font-medium text-foreground">Blockchain Integration</p>
              <p className="text-sm text-muted-foreground">
                MetaMask will ask for two approvals: first sign the EIP-712 product data, then confirm the
                blockchain transaction from your manufacturer wallet. The signature is not a transaction;
                only the second approval sends a transaction and pays gas. The backend never receives your private key.
                The product description is encrypted before it is stored on IPFS.
              </p>
            </div>
          </div>
        </CardContent>
      </Card>

      <Dialog open={issuedCodes !== null} onOpenChange={() => { /* closed only through the button */ }}>
        <DialogContent onInteractOutside={(event) => event.preventDefault()} onEscapeKeyDown={(event) => event.preventDefault()}>
          <DialogHeader>
            <DialogTitle>Product registered: save the secret code now</DialogTitle>
            <DialogDescription>
              Print the identifier code on the label and the secret code under a scratch-off layer.
              The secret code is shown only once and cannot be recovered.
            </DialogDescription>
          </DialogHeader>
          {issuedCodes && (
            <div className="space-y-3 text-sm">
              <p>Identifier code: <span className="font-mono">{issuedCodes.qrIdCode}</span></p>
              <p className="break-all">Secret code: <span className="font-mono">{issuedCodes.qrSecretCode}</span></p>
              <img src={issuedCodes.qrSecretImage} alt="Secret code QR" className="mx-auto h-48 w-48" />
              <Button variant="outline" asChild>
                <a href={issuedCodes.qrSecretImage} download={`secret-code-${issuedCodes.qrIdCode.replace(":", "-")}.png`}>
                  Download secret code image
                </a>
              </Button>
            </div>
          )}
          <DialogFooter>
            <Button onClick={proceedAfterRegistration}>I saved the secret code</Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  )
}
