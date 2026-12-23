import type { ReactNode } from "react";
import { Alerts } from "@/components/alerts";
import { Nav } from "@/components/nav";

export default function DashboardLayout({ children }: { children: ReactNode }) {
  return (
    <>
      <Nav />
      <main className="mx-auto max-w-6xl px-4 py-6">
        <Alerts />
        {children}
      </main>
    </>
  );
}
