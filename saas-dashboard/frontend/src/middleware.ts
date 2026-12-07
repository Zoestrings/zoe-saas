import { NextRequest, NextResponse } from "next/server"

function extractRoleFromJwt(token: string): string | null {
  try {
    const parts = token.split(".")
    if (parts.length !== 3) return null
    const base64 = parts[1].replace(/-/g, "+").replace(/_/g, "/")
    const json = atob(base64)
    const payload = JSON.parse(json) as {
      app_role?: string
      role?: string
      user_metadata?: { role?: string }
      app_metadata?: { role?: string }
    }
    const candidate =
      payload.app_role ||
      payload.app_metadata?.role ||
      payload.user_metadata?.role ||
      (payload.role && payload.role !== "authenticated" ? payload.role : null)
    return candidate || null
  } catch {
    return null
  }
}

export function middleware(request: NextRequest) {
  const { pathname } = request.nextUrl

  const authHeader = request.headers.get("authorization")
  const bearerToken = authHeader?.startsWith("Bearer ") ? authHeader.slice(7).trim() : null
  const token = request.cookies.get("zoe_token")?.value || bearerToken

  if (!token) {
    const loginUrl = new URL("/login", request.url)
    loginUrl.searchParams.set("redirect", pathname)
    return NextResponse.redirect(loginUrl)
  }

  const cookieRole = request.cookies.get("zoe_role")?.value
  const role = cookieRole || extractRoleFromJwt(token) || ""

  if (pathname.startsWith("/admin")) {
    if (role !== "super_admin") {
      return NextResponse.redirect(new URL("/owner/dashboard", request.url))
    }
  }

  if (pathname.startsWith("/owner")) {
    if (role === "super_admin") {
      return NextResponse.redirect(new URL("/admin/overview", request.url))
    }
    if (!role) {
      return NextResponse.redirect(new URL("/login", request.url))
    }
  }

  return NextResponse.next()
}

export const config = {
  matcher: ["/admin/:path*", "/owner/:path*"],
}
