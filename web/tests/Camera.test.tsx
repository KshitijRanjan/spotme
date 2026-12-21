import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import Camera from "@/components/Camera";

function fakeStream() {
  const track = { stop: vi.fn() };
  return { track, stream: { getTracks: () => [track] } as unknown as MediaStream };
}

function setMedia(getUserMedia: unknown) {
  Object.defineProperty(navigator, "mediaDevices", {
    value: getUserMedia ? { getUserMedia } : undefined,
    configurable: true,
  });
}

afterEach(() => {
  setMedia(undefined);
  vi.restoreAllMocks();
});

describe("Camera", () => {
  it("shows a message and file-upload fallback when permission is denied", async () => {
    setMedia(vi.fn().mockRejectedValue(new DOMException("no", "NotAllowedError")));
    render(<Camera onCapture={vi.fn()} />);
    expect(await screen.findByText(/camera access was blocked/i)).toBeInTheDocument();
    const input = screen.getByLabelText(/upload a selfie/i) as HTMLInputElement;
    expect(input.type).toBe("file");
    expect(input.accept).toBe("image/*");
  });

  it("falls back when there is no mediaDevices API (insecure context)", async () => {
    setMedia(undefined);
    render(<Camera onCapture={vi.fn()} />);
    expect(await screen.findByText(/camera isn.t available/i)).toBeInTheDocument();
    expect(screen.getByLabelText(/upload a selfie/i)).toBeInTheDocument();
  });

  it("requests a front camera and stops all tracks on unmount", async () => {
    const { track, stream } = fakeStream();
    const gum = vi.fn().mockResolvedValue(stream);
    setMedia(gum);
    const { unmount } = render(<Camera onCapture={vi.fn()} />);
    await waitFor(() => expect(gum).toHaveBeenCalledWith({ video: { facingMode: "user" } }));
    await screen.findByRole("button", { name: /take photo/i });
    expect(track.stop).not.toHaveBeenCalled();
    unmount();
    expect(track.stop).toHaveBeenCalled();
  });

  it("passes an uploaded file to onCapture", async () => {
    setMedia(vi.fn().mockRejectedValue(new DOMException("no", "NotAllowedError")));
    const onCapture = vi.fn();
    render(<Camera onCapture={onCapture} />);
    const input = (await screen.findByLabelText(/upload a selfie/i)) as HTMLInputElement;
    const file = new File(["abc"], "me.jpg", { type: "image/jpeg" });
    fireEvent.change(input, { target: { files: [file] } });
    await waitFor(() => expect(onCapture).toHaveBeenCalledWith(file));
  });
});

const MB = 1024 * 1024;

function stubCanvas(w = 4000, h = 3000) {
  const drawImage = vi.fn();
  const canvases: { width: number; height: number }[] = [];
  vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockImplementation(function (this: HTMLCanvasElement) {
    canvases.push(this);
    return { drawImage } as unknown as CanvasRenderingContext2D;
  });
  vi.spyOn(HTMLCanvasElement.prototype, "toBlob").mockImplementation((cb, type) =>
    cb(new Blob(["jpegdata"], { type: type ?? "image/jpeg" })),
  );
  const close = vi.fn();
  vi.stubGlobal("createImageBitmap", vi.fn().mockResolvedValue({ width: w, height: h, close }));
  return { drawImage, canvases, close };
}

async function fallbackInput() {
  setMedia(vi.fn().mockRejectedValue(new DOMException("no", "NotAllowedError")));
  const onCapture = vi.fn();
  render(<Camera onCapture={onCapture} />);
  const input = (await screen.findByLabelText(/upload a selfie/i)) as HTMLInputElement;
  return { input, onCapture };
}

function fileOf(name: string, type: string, size: number) {
  const f = new File(["x"], name, { type });
  Object.defineProperty(f, "size", { value: size });
  return f;
}

describe("Camera uploads", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("downscales a normal JPEG to <=1280px and re-encodes as JPEG", async () => {
    const { canvases } = stubCanvas(4000, 3000);
    const { input, onCapture } = await fallbackInput();
    fireEvent.change(input, { target: { files: [fileOf("big.jpg", "image/jpeg", 12 * MB)] } });
    await waitFor(() => expect(onCapture).toHaveBeenCalledTimes(1));
    const blob = onCapture.mock.calls[0][0] as Blob;
    expect(blob.type).toBe("image/jpeg");
    expect(canvases[0]).toMatchObject({ width: 1280, height: 960 });
  });

  it("shows a friendly message for an oversize HEIC and does not call onCapture", async () => {
    const { input, onCapture } = await fallbackInput();
    fireEvent.change(input, { target: { files: [fileOf("a.heic", "image/heic", 11 * MB)] } });
    expect(await screen.findByText(/that photo is too large/i)).toBeInTheDocument();
    expect(onCapture).not.toHaveBeenCalled();
  });

  it("passes a small HEIC through untouched", async () => {
    const { input, onCapture } = await fallbackInput();
    const f = fileOf("a.heic", "image/heic", 2 * MB);
    fireEvent.change(input, { target: { files: [f] } });
    await waitFor(() => expect(onCapture).toHaveBeenCalledWith(f));
  });

  it("passes a small file through when decoding fails", async () => {
    vi.stubGlobal("createImageBitmap", vi.fn().mockRejectedValue(new Error("bad")));
    const { input, onCapture } = await fallbackInput();
    const f = fileOf("a.png", "image/png", 3 * MB);
    fireEvent.change(input, { target: { files: [f] } });
    await waitFor(() => expect(onCapture).toHaveBeenCalledWith(f));
  });

  it("shows the message when decoding fails and the file is big", async () => {
    vi.stubGlobal("createImageBitmap", vi.fn().mockRejectedValue(new Error("bad")));
    const { input, onCapture } = await fallbackInput();
    fireEvent.change(input, { target: { files: [fileOf("a.png", "image/png", 11 * MB)] } });
    expect(await screen.findByText(/that photo is too large/i)).toBeInTheDocument();
    expect(onCapture).not.toHaveBeenCalled();
  });

  it("resets the input so the same file can be picked again", async () => {
    stubCanvas();
    const { input } = await fallbackInput();
    const f = fileOf("a.jpg", "image/jpeg", MB);
    Object.defineProperty(input, "files", { value: [f], configurable: true });
    fireEvent.change(input);
    expect(input.value).toBe("");
  });
});

describe("Camera capture", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("ignores a double tap on Take photo", async () => {
    const { stream } = fakeStream();
    setMedia(vi.fn().mockResolvedValue(stream));
    stubCanvas();
    Object.defineProperty(HTMLVideoElement.prototype, "videoWidth", { value: 640, configurable: true });
    Object.defineProperty(HTMLVideoElement.prototype, "videoHeight", { value: 480, configurable: true });
    const onCapture = vi.fn();
    render(<Camera onCapture={onCapture} />);
    const btn = await screen.findByRole("button", { name: /take photo/i });
    fireEvent.click(btn);
    fireEvent.click(btn);
    await waitFor(() => expect(onCapture).toHaveBeenCalled());
    expect(onCapture).toHaveBeenCalledTimes(1);
  });
});
