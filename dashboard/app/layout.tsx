import "./globals.css"
import type { ReactNode } from "react"

export const metadata = { title: "MCP Pulse · Trace explorer" }
export default function Layout({children}:{children:ReactNode}) {
  return <html lang="en"><body>{children}</body></html>
}
