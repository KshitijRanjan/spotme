import { render, screen, waitFor } from "@testing-library/react";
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
    const { fireEvent } = await import("@testing-library/react");
    fireEvent.change(input, { target: { files: [file] } });
    expect(onCapture).toHaveBeenCalledWith(file);
  });
});
