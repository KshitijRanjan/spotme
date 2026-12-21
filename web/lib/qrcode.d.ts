// Minimal typing for the one `qrcode` API we use (avoids an extra @types dependency).
declare module "qrcode" {
  export function toString(
    text: string,
    options: {
      type: "svg";
      errorCorrectionLevel?: "L" | "M" | "Q" | "H";
      margin?: number;
      color?: { dark?: string; light?: string };
    },
  ): Promise<string>;
  const QRCode: { toString: typeof toString };
  export default QRCode;
}
