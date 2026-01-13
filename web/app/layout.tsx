import "./globals.css";

export const metadata = {
  title: "AutoGLM Web",
  description: "Run PhoneAgent tasks and visualize steps",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="zh-CN">
      <body>{children}</body>
    </html>
  );
}

