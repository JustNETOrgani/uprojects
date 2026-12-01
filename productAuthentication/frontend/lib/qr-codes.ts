export interface LabelCodes {
  qr_id: string
  qr_secret?: string
}

/** Extract the visible identifier code (PA1:<id>) and the secret code (PS1:<hex>) from pasted text. */
export function parseLabelCodes(text: string): LabelCodes {
  const id = text.match(/PA1:\d+/)?.[0]
  const secret = text.match(/PS1:[0-9a-fA-F]+/)?.[0]
  return { qr_id: id ?? text.trim(), qr_secret: secret }
}
