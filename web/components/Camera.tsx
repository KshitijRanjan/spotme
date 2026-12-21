"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { encodeJpeg, prepareUpload } from "@/lib/image";
import styles from "./Camera.module.css";

type Props = { onCapture: (blob: Blob) => void };
type Status = "starting" | "live" | "fallback";

function stop(stream: MediaStream | null) {
  stream?.getTracks().forEach((t) => t.stop());
}

export default function Camera({ onCapture }: Props) {
  const videoRef = useRef<HTMLVideoElement>(null);
  const streamRef = useRef<MediaStream | null>(null);
  const [status, setStatus] = useState<Status>("starting");
  const [message, setMessage] = useState("");
  const [uploadError, setUploadError] = useState("");
  const capturedRef = useRef(false);

  useEffect(() => {
    let cancelled = false;
    async function start() {
      const md = typeof navigator !== "undefined" ? navigator.mediaDevices : undefined;
      if (!md?.getUserMedia) {
        setMessage(
          "The camera isn't available here (it needs a secure https page and a supported browser). You can upload a selfie instead.",
        );
        setStatus("fallback");
        return;
      }
      try {
        const stream = await md.getUserMedia({ video: { facingMode: "user" } });
        if (cancelled) {
          stop(stream);
          return;
        }
        streamRef.current = stream;
        if (videoRef.current) {
          videoRef.current.srcObject = stream;
          // autoplay normally handles this; ignore rejections / unsupported play()
          Promise.resolve(videoRef.current.play?.()).catch(() => {});
        }
        setStatus("live");
      } catch (e) {
        if (cancelled) return;
        const name = (e as { name?: string })?.name;
        setMessage(
          name === "NotFoundError" || name === "OverconstrainedError"
            ? "We couldn't find a camera on this device. You can upload a selfie instead."
            : "Camera access was blocked. Allow the camera in your browser settings, or upload a selfie instead.",
        );
        setStatus("fallback");
      }
    }
    start();
    return () => {
      cancelled = true;
      stop(streamRef.current);
      streamRef.current = null;
    };
  }, []);

  const capture = useCallback(async () => {
    const video = videoRef.current;
    if (!video || !video.videoWidth || capturedRef.current) return;
    capturedRef.current = true;
    const blob = await encodeJpeg(video, video.videoWidth, video.videoHeight);
    if (!blob) {
      capturedRef.current = false;
      setMessage("Couldn't capture the photo. Please try again.");
      return;
    }
    stop(streamRef.current);
    streamRef.current = null;
    onCapture(blob);
  }, [onCapture]);

  async function onFile(e: React.ChangeEvent<HTMLInputElement>) {
    const input = e.target;
    const file = input.files?.[0];
    input.value = ""; // allow re-picking the same file after a retake
    if (!file || capturedRef.current) return;
    setUploadError("");
    capturedRef.current = true;
    const blob = await prepareUpload(file);
    if (!blob) {
      capturedRef.current = false;
      setUploadError("That photo is too large — try another.");
      return;
    }
    stop(streamRef.current);
    streamRef.current = null;
    onCapture(blob);
  }

  return (
    <div className={styles.wrap}>
      {status !== "fallback" && (
        <div className={styles.frame}>
          <video ref={videoRef} className={styles.video} playsInline muted aria-label="Live camera preview" />
          {status === "starting" && <p className={styles.overlay}>Starting camera…</p>}
        </div>
      )}
      {status === "live" && (
        <button type="button" className="btn btn-primary" onClick={capture}>
          Take photo
        </button>
      )}
      {status === "fallback" && (
        <p role="status" className={styles.notice}>
          {message}
        </p>
      )}
      <label className={status === "fallback" ? "btn btn-primary" : styles.link}>
        <span>{status === "fallback" ? "Upload a selfie" : "Or upload a selfie instead"}</span>
        <input
          type="file"
          accept="image/*"
          capture="user"
          className={styles.file}
          onChange={onFile}
          aria-label="Upload a selfie"
        />
      </label>
      {uploadError && (
        <p role="alert" className={styles.notice}>
          {uploadError}
        </p>
      )}
      {status !== "fallback" && message && (
        <p role="alert" className={styles.notice}>
          {message}
        </p>
      )}
    </div>
  );
}
