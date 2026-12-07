"use client"

import { useEffect, useState } from "react"
import { Bell, Check, Clock, Sparkles } from "lucide-react"
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu"
import { Button } from "@/components/ui/button"
import { api } from "@/lib/api"

export interface NotificationItem {
  id: string
  message: string
  read_status: boolean
  category?: string
  created_at: string
}

export function NotificationBell() {
  const [notifications, setNotifications] = useState<NotificationItem[]>([])
  const [unreadCount, setUnreadCount] = useState(0)
  const [open, setOpen] = useState(false)

  const fetchNotifications = async () => {
    try {
      const data = await api.getNotifications()
      setNotifications(data?.notifications || [])
      setUnreadCount(data?.unread_count || 0)
    } catch {
      // Ignore transient polling errors
    }
  }

  useEffect(() => {
    fetchNotifications()
    const interval = setInterval(fetchNotifications, 30000)
    return () => clearInterval(interval)
  }, [])

  const handleOpenChange = async (nextOpen: boolean) => {
    setOpen(nextOpen)
    if (nextOpen && unreadCount > 0) {
      try {
        await api.markNotificationsRead()
        setUnreadCount(0)
        setNotifications((prev) => prev.map((n) => ({ ...n, read_status: true })))
      } catch {
        // Ignore
      }
    }
  }

  const handleMarkRead = async (e: React.MouseEvent) => {
    e.stopPropagation()
    try {
      await api.markNotificationsRead()
      setUnreadCount(0)
      setNotifications((prev) => prev.map((n) => ({ ...n, read_status: true })))
    } catch {
      // Ignore
    }
  }

  const formatTime = (iso?: string) => {
    if (!iso) return "Just now"
    try {
      const diffSec = Math.floor((Date.now() - new Date(iso).getTime()) / 1000)
      if (diffSec < 60) return "Just now"
      if (diffSec < 3600) return `${Math.floor(diffSec / 60)}m ago`
      if (diffSec < 86400) return `${Math.floor(diffSec / 3600)}h ago`
      return `${Math.floor(diffSec / 86400)}d ago`
    } catch {
      return "Recent"
    }
  }

  return (
    <DropdownMenu open={open} onOpenChange={handleOpenChange}>
      <DropdownMenuTrigger asChild>
        <Button
          variant="ghost"
          size="icon"
          aria-label="Notifications"
          className="relative h-9 w-9 rounded-full bg-neutral-900/80 border border-neutral-800 text-neutral-300 hover:text-white hover:border-neutral-700 cursor-pointer"
        >
          <Bell className="h-4 w-4" />
          {unreadCount > 0 && (
            <span
              aria-label={`${unreadCount} unread notifications`}
              className="absolute -top-0.5 -right-0.5 h-3 w-3 rounded-full bg-rose-500 border-2 border-[#0a0a0a]"
            />
          )}
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent
        align="end"
        className="w-80 bg-[#121212] border border-neutral-800 text-white rounded-2xl p-2 shadow-2xl"
      >
        <div className="flex items-center justify-between px-2 py-1.5">
          <span className="text-xs font-bold text-white flex items-center gap-1.5">
            <Sparkles className="h-3.5 w-3.5 text-[#00ff66]" />
            Notifications
          </span>
          {notifications.length > 0 && (
            <button
              type="button"
              onClick={handleMarkRead}
              className="text-[11px] text-[#00ff66] hover:underline flex items-center gap-1 cursor-pointer"
            >
              <Check className="h-3 w-3" />
              Mark read
            </button>
          )}
        </div>
        <DropdownMenuSeparator className="bg-neutral-800 my-1" />
        {notifications.length === 0 ? (
          <div className="px-3 py-6 text-center text-xs text-neutral-500">
            No notifications yet.
          </div>
        ) : (
          <div className="max-h-72 overflow-y-auto space-y-1">
            {notifications.slice(0, 10).map((item) => (
              <DropdownMenuItem
                key={item.id}
                className="flex flex-col items-start gap-1 rounded-xl px-3 py-2 text-xs focus:bg-neutral-900 cursor-default"
              >
                <span className="text-neutral-200 leading-snug">{item.message}</span>
                <span className="text-[10px] text-neutral-500 flex items-center gap-1">
                  <Clock className="h-2.5 w-2.5" />
                  {formatTime(item.created_at)}
                </span>
              </DropdownMenuItem>
            ))}
          </div>
        )}
      </DropdownMenuContent>
    </DropdownMenu>
  )
}
