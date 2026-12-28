import "./globals.css";

export const metadata = {
  title: "KitProof · School supplies",
  description: "Find and verify the cheapest school supplies with three local agents.",
};

export default function RootLayout({ children }) {
  return <html lang="en"><body>{children}</body></html>;
}
