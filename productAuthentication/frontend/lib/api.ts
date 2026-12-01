import type { TypedDataPayload } from "@/lib/metamask"

const API_BASE_URL = "http://localhost:8000/api/v1" //https://blockchain-anti-counterfeit.onrender.com/
const AUTH_BASE_URL = `${API_BASE_URL}/auth`
const BLOCKCHAIN_BASE_URL = `${API_BASE_URL}/blockchain`
const ANALYTICS_BASE_URL = `${API_BASE_URL}/analytics`

export interface LoginRequest {
  username: string
  password: string
}

export interface RegisterRequest {
  email: string
  password: string
  full_name: string
  role: string
  wallet_address: string
}

export interface AuthResponse {
  access_token: string
  token_type: string
}

export interface WalletChallenge {
  message: string
}

export interface User {
  id: number
  email: string
  full_name: string
  role: string
  wallet_address: string
}

export interface Product {
  id: number
  product_name: string
  manufacturing_date: string
  batch_number: string
  category: string
  qr_code_hash: string
  qr_code_path?: string
  qrcode?: {
    qr_code_path: string
    qr_code_hash: string
  }
  blockchain_id?: number | null
  ipfs_hash?: string | null
  ipfs_url?: string | null
  ipns_name?: string | null
  manufacturer_id: number
  is_active: boolean
  created_at: string
  updated_at: string
}

export interface PrepareProductRegistrationRequest {
  public: {
    productName: string
    category: string
    batchNumber: string
    manufacturingDate: string
  }
  confidential: {
    productDescription?: string
  }
  batchSize: number
}

export interface PreparedProductRegistration {
  prepId: string
  typedData: TypedDataPayload
  ipfsDigest: string
  deadline: number
}

export interface RegisteredProduct extends Product {
  qrIdCode: string
  qrSecretCode: string
  qrSecretImage: string
  transaction: {
    transactionHash: string
    blockNumber: number
    productId: number
  }
}

export interface ProductUpdate {
  product_name?: string
  manufacturing_date?: string
  batch_number?: string
  category?: ProductCategory
  is_active?: boolean
}

export class ApiError extends Error {
  constructor(
    message: string,
    public readonly status: number,
  ) {
    super(message)
    this.name = "ApiError"
  }
}

export enum ProductCategory {
  ELECTRONICS = "electronics",
  CLOTHING = "clothing",
  FOOD = "food",
  MEDICINE = "medicine",
  AUTOMOTIVE = "automotive",
  OTHER = "other",
}

export interface VerifyProductRequest {
  qr_id: string
  qr_secret?: string
  verifier: string
  mode?: "full" | "record-only"
  lat?: number
  lon?: number
}

export interface PipelineVerificationResult {
  result: "Authentic" | "Suspicious" | "Counterfeit" | "Inconclusive" | "RecordValid"
  score: number | null
  retryAfterSeconds: number | null
  reasons: string[]
  signals: Record<string, number>
  product: {
    productName?: string
    category?: string
    batchNumber?: string
    manufacturingDate?: string | number
  } | null
  receipt: {
    pid: number
    entryId: number
    entryHash: string
    headId: number
    headHash: string
    isFirst: boolean
    ts: number
    signature: string
  } | null
}

export interface QRCodeResponse {
  qr_code_path: string
  qr_code_url: string
  qr_hash: string
}

export interface BlockchainStatus {
  network: string
  chain_id: number
  latest_block: number
  contract_address: string
  connected: boolean
}

export interface BlockchainProduct {
  productId: number
  manufacturer: string
  ipfsDigest: string
  metadataHash: string
  batchNo: string
  batchSize: string
  registeredAt: number
  blockNumber: number
  state: number
}

export interface GrantRoleRequest {
  role: string
  account: string
}

export interface ManufacturerTransaction {
  from: string
  to: string
  data: string
  chainId: number
}

export interface PublishedLogHead {
  operator: string
  indexCid: string | null
  ipnsName: string | null
  headId: number
  headHash: string
  headSig: string | null
  ts: number
  publishedAt: number | null
  receiptDomain: {
    name: string
    version: string
    chainId: number | null
    verifyingContract: string | null
  }
}

export interface AnalyticsData {
  total_products: number
  total_verifications: number
  authentic_products: number
  counterfeit_products: number
  verification_trends: {
    date: string
    count: number
  }[]
  category_distribution: {
    category: string
    count: number
  }[]
  manufacturer_stats: {
    manufacturer_name: string
    product_count: number
    verification_count: number
  }[]
}

class ApiClient {
  
  private getAuthHeaders() {
    const token = localStorage.getItem("access_token")
    const headers: Record<string, string> = {}
    if (token) {
      headers.Authorization = `Bearer ${token}`
    }
    return headers
  }

  private async createApiError(response: Response, fallback: string): Promise<ApiError> {
    const error = (await response.json()) as {
      detail?: string | { loc?: unknown[]; msg?: string }[]
    }
    const detail = Array.isArray(error.detail)
      ? error.detail
          .map((item) => {
            const location = Array.isArray(item.loc) ? item.loc.slice(1).join(".") : ""
            return location ? `${location}: ${item.msg ?? "Invalid value"}` : item.msg
          })
          .filter((message): message is string => Boolean(message))
          .join("; ")
      : error.detail
    return new ApiError(detail || fallback, response.status)
  }

  async login(credentials: LoginRequest): Promise<AuthResponse> {
    const response = await fetch(`${API_BASE_URL}/auth/login`, {
      method: "POST",
      headers: {
        "Content-Type": "application/x-www-form-urlencoded",
      },
      body: new URLSearchParams({
        username: credentials.username,
        password: credentials.password,
      }),
    })

    if (!response.ok) {
      throw await this.createApiError(response, "Login failed")
    }

    return response.json()
  }

  async getWalletSignInChallenge(address: string): Promise<WalletChallenge> {
    const response = await fetch(`${AUTH_BASE_URL}/wallet/challenge`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ address }),
    })
    if (!response.ok) {
      throw await this.createApiError(response, "Could not start wallet sign-in")
    }
    return response.json()
  }

  async loginWithWallet(address: string, signature: string): Promise<AuthResponse> {
    const response = await fetch(`${AUTH_BASE_URL}/wallet/login`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ address, signature }),
    })
    if (!response.ok) {
      throw await this.createApiError(response, "Wallet sign-in failed")
    }
    return response.json()
  }

  async register(userData: RegisterRequest): Promise<User> {
    const response = await fetch(`${API_BASE_URL}/auth/register`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
      },
      body: JSON.stringify(userData),
    })

    if (!response.ok) {
      const error = await response.json()
      throw new Error(error.detail || "Registration failed")
    }

    return response.json()
  }

  async getCurrentUser(): Promise<User> {
    const response = await fetch(`${API_BASE_URL}/auth/me`, {
      headers: {
        ...this.getAuthHeaders(),
      },
    })

    if (!response.ok) {
      throw new Error("Failed to fetch user data")
    }

    return response.json()
  }

  async refreshToken(): Promise<AuthResponse> {
    const response = await fetch(`${API_BASE_URL}/auth/refresh`, {
      method: "POST",
      headers: {
        ...this.getAuthHeaders(),
      },
    })

    if (!response.ok) {
      throw new Error("Token refresh failed")
    }

    return response.json()
  }

  async getProducts(skip = 0, limit = 100): Promise<Product[]> {
    const response = await fetch(`${API_BASE_URL}/products/?skip=${skip}&limit=${limit}`, {
      headers: {
        ...this.getAuthHeaders(),
      },
    })

    if (!response.ok) {
      throw new Error("Failed to fetch products")
    }

    return response.json()
  }

  async getMyProducts(): Promise<Product[]> {
    const response = await fetch(`${API_BASE_URL}/products`, {
      headers: {
        "Content-Type": "application/json",
        ...this.getAuthHeaders(),
      },
    })

    if (!response.ok) {
      const error = await response.json()
      throw new Error(error.detail || "Failed to fetch your products")
    }

    return response.json()
  }

  async getProduct(productId: number): Promise<Product> {
    const response = await fetch(`${API_BASE_URL}/products/${productId}`, {
      headers: {
        ...this.getAuthHeaders(),
      },
    })

    if (!response.ok) {
      const error = await response.json()
      throw new Error(error.detail || "Failed to fetch product")
    }

    return response.json()
  }

  async getProductByQRCode(qrCodeHash: string): Promise<Product> {
    const response = await fetch(`${API_BASE_URL}/products/qr/${qrCodeHash}`, {
      headers: {
        ...this.getAuthHeaders(),
      },
    })

    if (!response.ok) {
      const error = await response.json()
      throw new Error(error.detail || "Failed to fetch product by QR code")
    }

    return response.json()
  }

  async updateProduct(productId: number, productData: ProductUpdate): Promise<Product> {
    const response = await fetch(`${API_BASE_URL}/products/${productId}`, {
      method: "PUT",
      headers: {
        "Content-Type": "application/json",
        ...this.getAuthHeaders(),
      },
      body: JSON.stringify(productData),
    })

    if (!response.ok) {
      const error = await response.json()
      throw new Error(error.detail || "Failed to update product")
    }

    return response.json()
  }

  async deleteProduct(productId: number): Promise<{ message: string }> {
    const response = await fetch(`${API_BASE_URL}/products/${productId}`, {
      method: "DELETE",
      headers: {
        ...this.getAuthHeaders(),
      },
    })

    if (!response.ok) {
      const error = await response.json()
      throw new Error(error.detail || "Failed to delete product")
    }

    return response.json()
  }

  async generateQRCode(productId: number): Promise<QRCodeResponse> {
    const response = await fetch(`${API_BASE_URL}/products/${productId}/qr-code`, {
      method: "POST",
      headers: {
        ...this.getAuthHeaders(),
      },
    })

    if (!response.ok) {
      const error = await response.json()
      throw new Error(error.detail || "Failed to generate QR code")
    }

    return response.json()
  }

  async prepareProductRegistration(
    request: PrepareProductRegistrationRequest,
  ): Promise<PreparedProductRegistration> {
    const response = await fetch(`${API_BASE_URL}/register/prepare`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        ...this.getAuthHeaders(),
      },
      body: JSON.stringify(request),
    })
    if (!response.ok) {
      throw await this.createApiError(response, "Could not prepare product registration")
    }
    return response.json()
  }

  async refreshPreparedProductRegistration(
    prepId: string,
  ): Promise<PreparedProductRegistration> {
    const response = await fetch(
      `${API_BASE_URL}/register/prepare/${encodeURIComponent(prepId)}/typed-data`,
      {
        method: "POST",
        headers: {
          ...this.getAuthHeaders(),
        },
      },
    )
    if (!response.ok) {
      throw await this.createApiError(response, "Could not refresh product registration data")
    }
    return response.json()
  }

  async submitProductRegistration(
    prepId: string,
    signature: string,
    transactionHash: string,
  ): Promise<RegisteredProduct> {
    const response = await fetch(`${API_BASE_URL}/register/submit`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        ...this.getAuthHeaders(),
      },
      body: JSON.stringify({ prepId, signature, transactionHash }),
    })
    if (!response.ok) {
      throw await this.createApiError(response, "Could not submit product registration")
    }
    return response.json()
  }

  async prepareProductRegistrationTransaction(
    prepId: string,
    signature: string,
  ): Promise<{ from: string; to: string; data: string; chainId: number }> {
    const response = await fetch(`${API_BASE_URL}/register/transaction`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        ...this.getAuthHeaders(),
      },
      body: JSON.stringify({ prepId, signature }),
    })
    if (!response.ok) {
      throw await this.createApiError(response, "Could not prepare registration transaction")
    }
    return response.json()
  }

  async getPublishedLogHead(): Promise<PublishedLogHead> {
    const response = await fetch(`${API_BASE_URL}/log/head`, {
      headers: { ...this.getAuthHeaders() },
      cache: "no-store",
    })
    if (!response.ok) {
      throw await this.createApiError(response, "Could not load the published scan-log head")
    }
    return response.json()
  }

  async verifyProduct(verificationData: VerifyProductRequest): Promise<PipelineVerificationResult> {
    const response = await fetch(`${API_BASE_URL}/verify`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
      },
      body: JSON.stringify({
        qr_id: verificationData.qr_id,
        qr_secret: verificationData.qr_secret,
        verifier: verificationData.verifier,
        mode: verificationData.mode ?? "full",
        lat: verificationData.lat,
        lon: verificationData.lon,
      }),
    })

    if (!response.ok) {
      const error = await response.json()
      throw new Error(error.detail || "Failed to verify product")
    }

    return response.json()
  }

  async getBlockchainStatus(): Promise<BlockchainStatus> {
    const response = await fetch(`${BLOCKCHAIN_BASE_URL}/status`, {
      headers: {
        ...this.getAuthHeaders(),
      },
    })

    if (!response.ok) {
      throw new Error("Failed to fetch blockchain status")
    }

    return response.json()
  }

  async getTotalProducts(): Promise<{ total_products: number }> {
    const response = await fetch(`${BLOCKCHAIN_BASE_URL}/products/count`, {
      headers: {
        ...this.getAuthHeaders(),
      },
    })

    if (!response.ok) {
      throw new Error("Failed to fetch total products")
    }

    return response.json()
  }

  async getBlockchainProduct(productId: number): Promise<BlockchainProduct> {
    const response = await fetch(`${BLOCKCHAIN_BASE_URL}/products/${productId}`, {
      headers: {
        ...this.getAuthHeaders(),
      },
    })

    if (!response.ok) {
      const error = await response.json()
      throw new Error(error.detail || "Failed to fetch blockchain product")
    }

    return response.json()
  }

  async prepareManufacturerTransaction(
    action: "register" | "suspend" | "revoke",
    address: string,
    certHash?: string,
  ): Promise<ManufacturerTransaction> {
    const response = await fetch(`${BLOCKCHAIN_BASE_URL}/manufacturers/transaction`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        ...this.getAuthHeaders(),
      },
      body: JSON.stringify({ action, address, ...(certHash ? { certHash } : {}) }),
    })

    if (!response.ok) {
      throw await this.createApiError(response, "Could not prepare manufacturer transaction")
    }

    return response.json()
  }

  async getDetailedNetworkInfo(): Promise<BlockchainStatus & { total_products: number; contract_address: string }> {
    const response = await fetch(`${BLOCKCHAIN_BASE_URL}/admin/network-info`, {
      headers: {
        ...this.getAuthHeaders(),
      },
    })

    if (!response.ok) {
      const error = await response.json()
      throw new Error(error.detail || "Failed to fetch detailed network info")
    }

    return response.json()
  }

  async getAnalytics(): Promise<AnalyticsData> {
    const response = await fetch(`${ANALYTICS_BASE_URL}/overview`, {
      headers: {
        ...this.getAuthHeaders(),
      },
    })

    if (!response.ok) {
      throw new Error("Failed to fetch analytics data")
    }

    return response.json()
  }

  async getVerificationTrends(range = "7d"): Promise<{ date: string; count: number }[]> {
    const response = await fetch(`${ANALYTICS_BASE_URL}/verification-trends?range=${range}`, {
      headers: {
        ...this.getAuthHeaders(),
      },
    })

    if (!response.ok) {
      throw new Error("Failed to fetch verification trends")
    }

    return response.json()
  }

  async getCategoryDistribution(): Promise<{ category: string; count: number }[]> {
    const response = await fetch(`${ANALYTICS_BASE_URL}/product-categories`, {
      headers: {
        ...this.getAuthHeaders(),
      },
    })

    if (!response.ok) {
      throw new Error("Failed to fetch category distribution")
    }

    return response.json()
  }
}

export const apiClient = new ApiClient()
