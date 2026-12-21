import type { Metadata, Viewport } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "SpotMe — find your photos",
  description: "Take a selfie and instantly find the event photos you're in.",
};
export const viewport: Viewport = { width: "device-width", initialScale: 1, themeColor: "#fbf6ef" };

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en">
      <body>
        <main className="page">{children}</main>
      </body>
    </html>
  );
}
