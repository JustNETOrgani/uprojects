// MetaMask integration utilities
export interface MetaMaskAccount {
  address: string
  balance?: string
}

interface EthereumProvider {
  isMetaMask?: boolean
  providers?: EthereumProvider[]
  request: (args: { method: string; params?: unknown[] }) => Promise<unknown>
  on: (event: string, callback: (accounts: string[]) => void) => void
  removeListener: (event: string, callback: (accounts: string[]) => void) => void
}

export interface TypedDataPayload {
  types: Record<string, Array<{ name: string; type: string }>>
  primaryType: string
  domain: Record<string, unknown>
  message: Record<string, unknown>
}

function getProviderErrorCode(error: unknown): number | undefined {
  if (typeof error !== "object" || error === null || !("code" in error)) {
    return undefined
  }
  return typeof error.code === "number" ? error.code : undefined
}

function getProviderErrorMessage(error: unknown): string {
  return error instanceof Error ? error.message : "Unknown wallet error."
}

class MetaMaskService {
  private getProvider(): EthereumProvider | undefined {
    if (typeof window === "undefined") {
      return undefined
    }

    const injectedProvider = window.ethereum
    return injectedProvider?.providers?.find((provider) => provider.isMetaMask)
      ?? (injectedProvider?.isMetaMask ? injectedProvider : undefined)
  }

  async isMetaMaskInstalled(): Promise<boolean> {
    return this.getProvider() !== undefined
  }

  async connectWallet(): Promise<MetaMaskAccount> {
    const provider = this.getProvider()
    if (!provider) {
      throw new Error(
        "MetaMask was not detected. Open this page in a browser with the MetaMask extension installed and enabled.",
      )
    }

    let result: unknown
    try {
      result = await provider.request({
        method: "eth_requestAccounts",
      })
    } catch (error) {
      const code =
        typeof error === "object" && error !== null && "code" in error
          ? error.code
          : undefined

      if (code === 4001) {
        throw new Error("MetaMask connection was rejected. Approve the connection request in MetaMask.")
      }
      if (code === -32002) {
        throw new Error("A MetaMask connection request is already pending. Open MetaMask and respond to it.")
      }
      if (error instanceof Error) {
        throw new Error(`MetaMask connection failed: ${error.message}`)
      }
      throw new Error("MetaMask connection failed for an unknown reason.")
    }

    if (!Array.isArray(result) || typeof result[0] !== "string") {
      throw new Error("No MetaMask account is available. Unlock MetaMask and select an account.")
    }

    return { address: result[0] }
  }

  async signTypedData(
    expectedAddress: string,
    typedData: TypedDataPayload,
  ): Promise<string> {
    const provider = this.getProvider()
    if (!provider) {
      throw new Error("MetaMask was not detected. Install or enable the MetaMask extension.")
    }

    const account = await this.connectWallet()
    if (account.address.toLowerCase() !== expectedAddress.toLowerCase()) {
      throw new Error(
        `Select manufacturer wallet ${expectedAddress} in MetaMask before signing.`,
      )
    }

    const expectedChainId = Number(typedData.domain.chainId)
    if (!Number.isSafeInteger(expectedChainId) || expectedChainId <= 0) {
      throw new Error("Registration typed data contains an invalid chain ID.")
    }

    const currentChainId = await provider.request({ method: "eth_chainId" })
    if (
      typeof currentChainId !== "string" ||
      Number.parseInt(currentChainId, 16) !== expectedChainId
    ) {
      const targetChainId = `0x${expectedChainId.toString(16)}`
      try {
        await provider.request({
          method: "wallet_switchEthereumChain",
          params: [{ chainId: targetChainId }],
        })
      } catch (error) {
        if (getProviderErrorCode(error) === 4902 && expectedChainId === 1337) {
          await provider.request({
            method: "wallet_addEthereumChain",
            params: [
              {
                chainId: targetChainId,
                chainName: "Hardhat Local",
                nativeCurrency: { name: "Ether", symbol: "ETH", decimals: 18 },
                rpcUrls: ["http://127.0.0.1:8545"],
              },
            ],
          })
        } else {
          throw new Error(
            `Switch MetaMask to network ${expectedChainId} before signing. ${getProviderErrorMessage(error)}`,
          )
        }
      }
    }

    const verifiedChainId = await provider.request({ method: "eth_chainId" })
    if (
      typeof verifiedChainId !== "string" ||
      Number.parseInt(verifiedChainId, 16) !== expectedChainId
    ) {
      throw new Error(`MetaMask must be switched to network ${expectedChainId} before signing.`)
    }

    try {
      const signature = await provider.request({
        method: "eth_signTypedData_v4",
        params: [account.address, JSON.stringify(typedData)],
      })
      if (typeof signature !== "string" || !/^0x[a-fA-F0-9]{130}$/.test(signature)) {
        throw new Error("MetaMask returned an invalid EIP-712 signature.")
      }
      return signature
    } catch (error) {
      if (getProviderErrorCode(error) === 4001) {
        throw new Error("Product registration signature was rejected in MetaMask.")
      }
      throw new Error(`MetaMask could not sign product registration: ${getProviderErrorMessage(error)}`)
    }
  }

  async signMessage(expectedAddress: string, message: string): Promise<string> {
    const provider = this.getProvider()
    if (!provider) {
      throw new Error("MetaMask was not detected. Install or enable the MetaMask extension.")
    }

    const account = await this.connectWallet()
    if (account.address.toLowerCase() !== expectedAddress.toLowerCase()) {
      throw new Error(`Select wallet ${expectedAddress} in MetaMask before signing.`)
    }

    try {
      const encodedMessage = `0x${Array.from(new TextEncoder().encode(message))
        .map((byte) => byte.toString(16).padStart(2, "0"))
        .join("")}`
      const signature = await provider.request({
        method: "personal_sign",
        params: [encodedMessage, account.address],
      })
      if (typeof signature !== "string" || !/^0x[a-fA-F0-9]{130}$/.test(signature)) {
        throw new Error("MetaMask returned an invalid wallet signature.")
      }
      return signature
    } catch (error) {
      if (getProviderErrorCode(error) === 4001) {
        throw new Error("Wallet sign-in signature was rejected in MetaMask.")
      }
      throw new Error(`MetaMask could not sign the wallet sign-in request: ${getProviderErrorMessage(error)}`)
    }
  }

  async sendTransaction(
    from: string,
    to: string,
    data: string,
    expectedChainId: number,
  ): Promise<string> {
    const provider = this.getProvider()
    if (!provider) {
      throw new Error("MetaMask was not detected. Install or enable the MetaMask extension.")
    }

    let accounts: unknown
    try {
      accounts = await provider.request({ method: "eth_requestAccounts" })
    } catch (error) {
      const code = getProviderErrorCode(error)
      if (code === 4001) {
        throw new Error("MetaMask account access was rejected. Connect the authorized wallet and try again.")
      }
      if (code === -32002) {
        throw new Error("A MetaMask request is already pending. Open MetaMask and respond to it.")
      }
      throw new Error(`Could not connect to MetaMask: ${getProviderErrorMessage(error)}`)
    }

    if (!Array.isArray(accounts) || typeof accounts[0] !== "string") {
      throw new Error("No wallet account is available. Unlock MetaMask and try again.")
    }
    if (accounts[0].toLowerCase() !== from.toLowerCase()) {
      throw new Error(
        `Select wallet ${from} in MetaMask before signing. The currently selected wallet is ${accounts[0]}.`,
      )
    }

    let chainId: unknown
    try {
      chainId = await provider.request({ method: "eth_chainId" })
    } catch (error) {
      throw new Error(`Could not read the MetaMask network: ${getProviderErrorMessage(error)}`)
    }

    if (typeof chainId !== "string") {
      throw new Error("MetaMask returned an invalid network ID. Check the selected network and try again.")
    }

    if (Number.parseInt(chainId, 16) !== expectedChainId) {
      const targetChainId = `0x${expectedChainId.toString(16)}`
      try {
        await provider.request({
          method: "wallet_switchEthereumChain",
          params: [{ chainId: targetChainId }],
        })
      } catch (error) {
        if (getProviderErrorCode(error) === 4902 && expectedChainId === 1337) {
          try {
            await provider.request({
              method: "wallet_addEthereumChain",
              params: [
                {
                  chainId: targetChainId,
                  chainName: "Hardhat Local",
                  nativeCurrency: { name: "Ether", symbol: "ETH", decimals: 18 },
                  rpcUrls: ["http://127.0.0.1:8545"],
                },
              ],
            })
          } catch (addError) {
            throw new Error(`Could not add the Hardhat network to MetaMask: ${getProviderErrorMessage(addError)}`)
          }
        } else {
          throw new Error(
            `Switch MetaMask to network ${expectedChainId} before submitting. ${getProviderErrorMessage(error)}`,
          )
        }
      }

      chainId = await provider.request({ method: "eth_chainId" })
      if (typeof chainId !== "string" || Number.parseInt(chainId, 16) !== expectedChainId) {
        throw new Error(`MetaMask must be switched to network ${expectedChainId} before signing.`)
      }
    }

    let transactionHash: unknown
    try {
      transactionHash = await provider.request({
        method: "eth_sendTransaction",
        params: [{ from, to, data }],
      })
    } catch (error) {
      const code = getProviderErrorCode(error)
      if (code === 4001) {
        throw new Error("The transaction was rejected in MetaMask.")
      }
      if (code === -32002) {
        throw new Error("A MetaMask request is already pending. Open MetaMask and respond to it.")
      }
      throw new Error(`MetaMask could not submit the transaction: ${getProviderErrorMessage(error)}`)
    }

    if (typeof transactionHash !== "string" || !/^0x[a-fA-F0-9]{64}$/.test(transactionHash)) {
      throw new Error("MetaMask returned an invalid transaction hash.")
    }

    return transactionHash
  }

  async waitForTransaction(transactionHash: string): Promise<void> {
    const provider = this.getProvider()
    if (!provider) {
      throw new Error("MetaMask was not detected while waiting for the transaction.")
    }

    for (let attempt = 0; attempt < 120; attempt += 1) {
      const receipt = await provider.request({
        method: "eth_getTransactionReceipt",
        params: [transactionHash],
      })
      if (receipt !== null) {
        if (
          typeof receipt !== "object" ||
          !("status" in receipt) ||
          receipt.status !== "0x1"
        ) {
          throw new Error(`Transaction ${transactionHash} failed on-chain.`)
        }
        return
      }
      await new Promise((resolve) => setTimeout(resolve, 1000))
    }
    throw new Error(`Transaction ${transactionHash} is still pending. Check its status before retrying.`)
  }

  async getCurrentAccount(): Promise<string | null> {
    const provider = this.getProvider()
    if (!provider) {
      return null
    }
    try {
      const result = await provider.request({
        method: "eth_accounts",
      })
      return Array.isArray(result) && typeof result[0] === "string" ? result[0] : null
    } catch (error) {
      return null
    }
  }

  onAccountsChanged(callback: (accounts: string[]) => void) {
    this.getProvider()?.on("accountsChanged", callback)
  }

  removeAccountsChangedListener(callback: (accounts: string[]) => void) {
    this.getProvider()?.removeListener("accountsChanged", callback)
  }
}

export const metaMaskService = new MetaMaskService()

// Extend Window interface for TypeScript
declare global {
  interface Window {
    ethereum?: EthereumProvider
  }
}
