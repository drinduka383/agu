#!/usr/bin/env sh
# agu one-line installer for Linux, Raspberry Pi (arm64), and macOS.
# Usage:
#   curl -fsSL https://raw.githubusercontent.com/drinduka383/agu/main/install.sh | sh
#   curl -fsSL https://raw.githubusercontent.com/drinduka383/agu/main/install.sh | sh -s -- --from-source
set -eu

REPO="${AGU_REPO:-drinduka383/agu}"
INSTALL_DIR="${AGU_INSTALL_DIR:-$HOME/.local/bin}"
FROM_SOURCE=0

for arg in "$@"; do
  case "$arg" in
    --from-source) FROM_SOURCE=1 ;;
    -h|--help)
      printf "Usage: install.sh [--from-source]\n"
      exit 0
      ;;
  esac
done

OS="$(uname -s | tr '[:upper:]' '[:lower:]')"
ARCH="$(uname -m)"

case "$OS" in
  linux)  GOOS="linux" ;;
  darwin) GOOS="darwin" ;;
  *)
    printf "Unsupported OS: %s\n" "$OS" >&2
    exit 1
    ;;
esac

case "$ARCH" in
  x86_64|amd64)  GOARCH="amd64" ;;
  aarch64|arm64) GOARCH="arm64" ;;
  *)
    printf "Unsupported architecture: %s\n" "$ARCH" >&2
    exit 1
    ;;
esac

mkdir -p "$INSTALL_DIR"
TARGET="$INSTALL_DIR/agu"

if [ "$FROM_SOURCE" -eq 1 ]; then
  if ! command -v go >/dev/null 2>&1; then
    printf "Go 1.27+ is required for --from-source\n" >&2
    exit 1
  fi
  printf "Building agu from source via go install...\n"
  GOBIN="$INSTALL_DIR" CGO_ENABLED=0 go install "github.com/${REPO}/cmd/agu@latest"
else
  ASSET="agu-${GOOS}-${GOARCH}"
  BASE_URL="https://github.com/${REPO}/releases/latest/download"
  TMP_DIR="$(mktemp -d)"
  trap 'rm -rf "$TMP_DIR"' EXIT

  printf "Downloading %s (%s/%s)...\n" "$ASSET" "$GOOS" "$GOARCH"
  if ! curl -fsSL "${BASE_URL}/${ASSET}" -o "${TMP_DIR}/agu"; then
    printf "No prebuilt release binary found yet. Pass --from-source if Go is installed.\n" >&2
    exit 1
  fi

  if curl -fsSL "${BASE_URL}/checksums.txt" -o "${TMP_DIR}/checksums.txt" 2>/dev/null; then
    EXPECTED="$(grep " ${ASSET}\$" "${TMP_DIR}/checksums.txt" | awk '{print $1}' | head -n 1 || true)"
    if [ -n "$EXPECTED" ]; then
      if command -v sha256sum >/dev/null 2>&1; then
        ACTUAL="$(sha256sum "${TMP_DIR}/agu" | awk '{print $1}')"
      elif command -v shasum >/dev/null 2>&1; then
        ACTUAL="$(shasum -a 256 "${TMP_DIR}/agu" | awk '{print $1}')"
      else
        ACTUAL="$EXPECTED"
      fi
      if [ "$ACTUAL" != "$EXPECTED" ]; then
        printf "SHA-256 mismatch for %s\n" "$ASSET" >&2
        exit 1
      fi
    fi
  fi

  chmod +x "${TMP_DIR}/agu"
  mv "${TMP_DIR}/agu" "$TARGET"
fi

printf "\nInstalled agu to %s\n" "$TARGET"
case ":${PATH}:" in
  *":${INSTALL_DIR}:"*) ;;
  *)
    printf "Add %s to your PATH:\n  export PATH=\"%s:\$PATH\"\n" "$INSTALL_DIR" "$INSTALL_DIR"
    ;;
esac
printf "\nNext step:\n  agu setup     # open local settings & zero-setup hosting studio\n"
