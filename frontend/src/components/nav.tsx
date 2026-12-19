"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useState } from "react";
import { logout } from "@/lib/api";
import { Button } from "./ui";

const LINKS = [
  ["/", "Queue"],
  ["/emails", "Emails"],
  ["/activity", "Activity"],
  ["/audit", "Audit log"],
  ["/metrics", "Metrics"],
  ["/settings", "Settings"],
] as const;

export function Nav() {
  const pathname = usePathname();
  const router = useRouter();
  const [failed, setFailed] = useState(false);

  async function signOut() {
    try {
      await logout();
      router.replace("/login");
    } catch {
      setFailed(true);
    }
  }

  return (
    <header className="border-b border-line bg-surface">
      <div className="mx-auto flex max-w-6xl flex-wrap items-center gap-x-6 gap-y-2 px-4 py-3">
        <span className="font-semibold">MailPilot</span>
        <nav
          aria-label="Main"
          className="order-last -mx-2 flex w-full flex-wrap sm:order-none sm:w-auto"
        >
          {LINKS.map(([href, label]) => {
            const current = href === "/" ? pathname === "/" : pathname.startsWith(href);
            return (
              <Link
                key={href}
                href={href}
                aria-current={current ? "page" : undefined}
                className={`rounded-md px-2 py-1 text-sm ${current ? "bg-wash font-medium text-ink" : "text-muted hover:text-ink"}`}
              >
                {label}
              </Link>
            );
          })}
        </nav>
        <Button className="ml-auto" onClick={signOut}>
          {failed ? "Sign out failed, retry" : "Sign out"}
        </Button>
      </div>
    </header>
  );
}
