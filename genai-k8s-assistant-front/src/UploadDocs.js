import React, { useState, useRef } from "react";
import axios from "axios";
import "./UploadDocs.css";

const ALLOWED_TYPES = ["application/pdf", "text/plain", "application/json"];
const MAX_FILE_SIZE_MB = 10;
const MAX_FILE_SIZE_BYTES = MAX_FILE_SIZE_MB * 1024 * 1024;

function UploadDocs() {
  const [file, setFile] = useState(null);
  const [status, setStatus] = useState("");
  const [uploading, setUploading] = useState(false);
  const [progress, setProgress] = useState(0);

  const fileInputRef = useRef(null);

  const validateFile = (selectedFile) => {
    if (!selectedFile) return null;

    if (!ALLOWED_TYPES.includes(selectedFile.type)) {
      return "❌ Only PDF, TXT, and JSON files are allowed.";
    }

    if (selectedFile.size > MAX_FILE_SIZE_BYTES) {
      return `❌ File too large. Maximum size is ${MAX_FILE_SIZE_MB}MB.`;
    }

    return null; // valid
  };

  const handleFileChange = (selectedFile) => {
    const validationError = validateFile(selectedFile);
    if (validationError) {
      setStatus(validationError);
      setFile(null);
      return;
    }
    setFile(selectedFile);
    setStatus("");
    setProgress(0);
  };

  const handleUpload = async () => {
    if (!file) {
      setStatus("⚠️ Please select a file first.");
      return;
    }

    const formData = new FormData();
    formData.append("file", file);

    try {
      setUploading(true);
      setProgress(0);
      setStatus("⏳ Uploading...");

      await axios.post("/k8s-ai-api/upload-doc", formData, {
        headers: { "Content-Type": "multipart/form-data" },
        onUploadProgress: (progressEvent) => {
          const percent = Math.round(
            (progressEvent.loaded * 100) / progressEvent.total
          );
          setProgress(percent);
          setStatus(`⏳ Uploading... ${percent}%`);
        },
      });

      setStatus("⚙️ Running ingestion pipeline...");
      setProgress(100);

      await axios.post("/k8s-ai-api/ingest");

      setStatus("✅ Ingestion complete! Your docs are ready.");
      setFile(null);
      setProgress(0);

      // Reset the file input so the same file can be re-selected if needed
      if (fileInputRef.current) fileInputRef.current.value = "";
    } catch (err) {
      console.error(err);
      const msg =
        err.response?.data?.message || "Upload failed. Please try again.";
      setStatus(`❌ ${msg}`);
      setProgress(0);
    } finally {
      setUploading(false);
    }
  };

  const handleDrop = (e) => {
    e.preventDefault();
    handleFileChange(e.dataTransfer.files[0]);
  };

  const handleDragOver = (e) => e.preventDefault();

  const formatSize = (bytes) => {
    if (bytes < 1024) return `${bytes} B`;
    if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
    return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
  };

  return (
    <div className="upload-container">
      <div className="upload-card">
        <h2>📄 Document Ingestion</h2>
        <p className="subtitle">
          Upload Kubernetes docs or logs to enhance AI responses.
          <br />
          <span className="subtitle-meta">PDF, TXT, JSON · Max {MAX_FILE_SIZE_MB}MB</span>
        </p>

        {/* Drop zone */}
        <div
          className={`upload-box ${file ? "has-file" : ""}`}
          onClick={() => fileInputRef.current?.click()}
          onDragOver={handleDragOver}
          onDrop={handleDrop}
          role="button"
          tabIndex={0}
          onKeyDown={(e) => e.key === "Enter" && fileInputRef.current?.click()}
          aria-label="Upload file drop zone"
        >
          <input
            type="file"
            ref={fileInputRef}
            accept=".pdf,.txt,.json"
            onChange={(e) => handleFileChange(e.target.files[0])}
            style={{ display: "none" }}
          />

          {file ? (
            <div className="file-info">
              <span className="file-icon">📎</span>
              <span className="file-name">{file.name}</span>
              <span className="file-size">{formatSize(file.size)}</span>
            </div>
          ) : (
            <div className="upload-hint">
              <span className="upload-icon">⬆️</span>
              <p>Drag &amp; drop or click to select a file</p>
            </div>
          )}
        </div>

        {/* Progress bar (visible only during upload) */}
        {uploading && (
          <div className="progress-track">
            <div
              className="progress-bar"
              style={{ width: `${progress}%` }}
            />
          </div>
        )}

        {/* Upload button */}
        <button
          className="upload-btn"
          onClick={handleUpload}
          disabled={uploading || !file}
        >
          {uploading ? "Processing..." : "Upload & Ingest"}
        </button>

        {/* Status message */}
        {status && <div className="status-text">{status}</div>}
      </div>
    </div>
  );
}

export default UploadDocs;