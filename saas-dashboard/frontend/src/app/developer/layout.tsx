"use client"

import { RoleAwareShell } from "@/components/layout/role-aware-shell"

export default function DeveloperLayout({
  children,
}: {
  children: React.ReactNode
}) {
  return (
    <RoleAwareShell loadingLabel="Loading Developer Portal...">
      {children}
    </RoleAwareShell>
  )
}
