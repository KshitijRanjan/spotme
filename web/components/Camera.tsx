"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import styles from "./Camera.module.css";

const MAX_SIDE = 1280;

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

  const capture = useCallback(() => {
    const video = videoRef.current;
    if (!video || !video.videoWidth) return;
    const scale = Math.min(1, MAX_SIDE / Math.max(video.videoWidth, video.videoHeight));
    const canvas = document.createElement("canvas");
    canvas.width = Math.round(video.videoWidth * scale);
    canvas.height = Math.round(video.videoHeight * scale);
    canvas.getContext("2d")?.drawImage(video, 0, 0, canvas.width, canvas.height);
    canvas.toBlob(
      (blob) => {
        if (!blob) {
          setMessage("Couldn't capture the photo. Please try again.");
          return;
        }
        stop(streamRef.current);
        streamRef.current = null;
        onCapture(blob);
      },
      "image/jpeg",
      0.9,
    );
  }, [onCapture]);

  function onFile(e: React.ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0];
    if (file) onCapture(file);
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
      {status !== "fallback" && message && (
        <p role="alert" className={styles.notice}>
          {message}
        </p>
      )}
    </div>
  );
}
