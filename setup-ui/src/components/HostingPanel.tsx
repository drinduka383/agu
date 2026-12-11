import * as React from "react";
import { Check, Copy, ExternalLink, RefreshCw, Usb } from "lucide-react";

import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs";

interface SystemTailscaleInfo {
  installed: boolean;
  logged_in: boolean;
  dns_name?: string;
  funnel_active?: boolean;
  public_url?: string;
  detail?: string;
}

interface FunnelStatus {
  state: string;
  hostname?: string;
  auth_url?: string;
  public_url?: string;
  error?: string;
}

interface KoboDevice {
  mount_root: string;
  config_path: string;
  already_paired: boolean;
  current_host?: string;
}

interface HostStatusResp {
  ok?: boolean;
  os?: string;
  system_tailscale?: SystemTailscaleInfo;
  embedded_funnel?: FunnelStatus;
  kobo_devices?: KoboDevice[];
}

interface ReaderLinksResp {
  ok?: boolean;
  snippet?: string;
  api_endpoint?: string;
  opds_url?: string;
  shelf_url?: string;
  latest_epub_url?: string;
  error?: string;
}

interface HostingPanelProps {
  stateDir: string;
  postJson: <T = Record<string, unknown>>(
    endpoint: string,
    payload: unknown
  ) => Promise<T & { ok?: boolean; error?: string }>;
  onToast: (message: string) => void;
}

export function HostingPanel({ stateDir, postJson, onToast }: HostingPanelProps) {
  const [hostStatus, setHostStatus] = React.useState<HostStatusResp | null>(null);
  const [mode, setMode] = React.useState<"tsnet" | "system-tailscale" | "domain">("tsnet");
  const [hostname, setHostname] = React.useState("agu");
  const [publicUrl, setPublicUrl] = React.useState("");
  const [domain, setDomain] = React.useState("");
  const [morningTime, setMorningTime] = React.useState("06:30");

  const [busy, setBusy] = React.useState(false);
  const [pingNote, setPingNote] = React.useState<{ ok: boolean; text: string } | null>(null);
  const [opdsNote, setOpdsNote] = React.useState<{ ok: boolean; text: string } | null>(null);
  const [links, setLinks] = React.useState<ReaderLinksResp | null>(null);
  const [confirmPair, setConfirmPair] = React.useState(false);
  const [serviceNote, setServiceNote] = React.useState("");

  const refreshStatus = React.useCallback(async () => {
    try {
      const res = await fetch("/api/host/status");
      const data = (await res.json()) as HostStatusResp;
      setHostStatus(data);
      const embUrl = data.embedded_funnel?.public_url;
      const sysUrl = data.system_tailscale?.public_url;
      if (embUrl) {
        setPublicUrl((prev) => prev || embUrl);
      } else if (sysUrl) {
        setPublicUrl((prev) => prev || sysUrl);
        if (data.system_tailscale?.logged_in) {
          setMode((prev) => (prev === "tsnet" && !data.embedded_funnel?.public_url ? "system-tailscale" : prev));
        }
      }
    } catch {
      // Ignore transient loopback errors.
    }
  }, []);

  React.useEffect(() => {
    void refreshStatus();
  }, [refreshStatus]);

  const funnelState = hostStatus?.embedded_funnel?.state || "idle";
  React.useEffect(() => {
    if (funnelState !== "starting" && funnelState !== "needs_login") return;
    const id = window.setInterval(() => void refreshStatus(), 2500);
    return () => window.clearInterval(id);
  }, [funnelState, refreshStatus]);

  const activeUrl =
    mode === "domain"
      ? domain.trim()
        ? `https://${domain.trim().replace(/^https?:\/\//i, "").replace(/\/+$/, "")}`
        : ""
      : publicUrl.trim();

  const startEmbeddedFunnel = async () => {
    setBusy(true);
    const res = await postJson<{ embedded_funnel?: FunnelStatus }>("/api/host/funnel-start", {
      state_dir: stateDir,
      hostname: hostname.trim() || "agu",
    });
    setBusy(false);
    if (!res.ok) {
      onToast(res.error || "Could not start built-in Funnel");
      return;
    }
    onToast("Starting built-in Tailscale Funnel…");
    void refreshStatus();
  };

  const enableSystemFunnel = async () => {
    setBusy(true);
    const res = await postJson<{ public_url?: string }>("/api/host/system-funnel", { port: 8787 });
    setBusy(false);
    if (!res.ok) {
      onToast(res.error || "Could not enable Tailscale Funnel");
      return;
    }
    if (res.public_url) setPublicUrl(res.public_url);
    onToast("System Tailscale Funnel enabled");
    void refreshStatus();
  };

  const testPing = async () => {
    if (!activeUrl) return;
    setBusy(true);
    const res = await postJson<{ ok?: boolean; detail?: string }>("/api/host/ping", { public_url: activeUrl });
    setBusy(false);
    setPingNote({ ok: Boolean(res.ok), text: res.detail || (res.ok ? "HTTPS reachable" : "Check failed") });
  };

  const verifyOpds = async () => {
    if (!activeUrl) return;
    setBusy(true);
    const res = await postJson<{ ok?: boolean; detail?: string }>("/api/deliver/verify-opds", {
      state_dir: stateDir,
      public_url: activeUrl,
    });
    setBusy(false);
    setOpdsNote({ ok: Boolean(res.ok), text: res.detail || (res.ok ? "OPDS 1.2 verified" : "OPDS check failed") });
  };

  const loadLinks = async () => {
    if (!activeUrl) return;
    setBusy(true);
    const res = await postJson<ReaderLinksResp>("/api/host/reader-links", {
      state_dir: stateDir,
      public_url: activeUrl,
    });
    setBusy(false);
    if (!res.ok) {
      onToast(res.error || "Could not generate reader links");
      return;
    }
    setLinks(res);
  };

  const pairKoboDevice = async (configPath: string) => {
    if (!confirmPair || !activeUrl) return;
    setBusy(true);
    const res = await postJson<{ backup_path?: string }>("/api/host/pair-kobo", {
      config_path: configPath,
      state_dir: stateDir,
      public_url: activeUrl,
      confirm: true,
    });
    setBusy(false);
    if (!res.ok) {
      onToast(res.error || "Pairing failed");
      return;
    }
    setConfirmPair(false);
    onToast("Backed up config and paired Kobo. Safely eject and tap Sync.");
    void refreshStatus();
  };

  const installService = async () => {
    setBusy(true);
    const res = await postJson<{ result?: { detail?: string } }>("/api/host/install-service", {
      state_dir: stateDir,
      mode,
      public_url: activeUrl,
      domain: domain.trim(),
      hostname: hostname.trim() || "agu",
      morning_time: morningTime.trim() || "06:30",
      port: 8787,
    });
    setBusy(false);
    if (!res.ok) {
      onToast(res.error || "Could not install background service");
      return;
    }
    setServiceNote(res.result?.detail || "Background service installed.");
    onToast("Background service installed");
  };

  const copyValue = async (val: string, label: string) => {
    try {
      await navigator.clipboard.writeText(val);
      onToast(label);
    } catch {
      onToast("Clipboard unavailable");
    }
  };

  const sysTS = hostStatus?.system_tailscale;
  const emb = hostStatus?.embedded_funnel;
  const devices = hostStatus?.kobo_devices || [];

  return (
    <div className="space-y-4 border-t border-border pt-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="space-y-0.5">
          <div className="text-xs font-medium text-foreground">HTTPS hosting &amp; e-reader links</div>
          <p className="text-xs text-muted-foreground">
            Expose your private OPDS 1.2 catalog, web shelf, and Kobo Sync endpoint over trusted HTTPS.
          </p>
        </div>
        <Tabs value={mode} onValueChange={(v) => setMode(v as typeof mode)}>
          <TabsList size="sm" aria-label="Hosting mode">
            <TabsTrigger value="tsnet" className="px-2.5 text-xs">Built-in Tailscale</TabsTrigger>
            <TabsTrigger value="system-tailscale" className="px-2.5 text-xs">System Tailscale</TabsTrigger>
            <TabsTrigger value="domain" className="px-2.5 text-xs">Own domain</TabsTrigger>
          </TabsList>
        </Tabs>
      </div>

      {mode === "tsnet" ? (
        <div className="space-y-2.5">
          <div className="flex flex-wrap items-center gap-2">
            <Input
              aria-label="Tailscale node name"
              value={hostname}
              onChange={(e) => setHostname(e.target.value)}
              placeholder="agu"
              className="w-40"
            />
            <Button variant="outline" size="sm" disabled={busy} onClick={startEmbeddedFunnel}>
              {emb?.state === "running" ? "Running" : emb?.state === "starting" ? "Starting…" : "Connect Tailscale"}
            </Button>
            {emb?.auth_url ? (
              <a
                href={emb.auth_url}
                target="_blank"
                rel="noreferrer"
                className="inline-flex h-8 items-center gap-1.5 rounded-md bg-primary px-3 text-xs font-medium text-primary-foreground"
              >
                Sign in with Tailscale
                <ExternalLink className="size-3" aria-hidden="true" />
              </a>
            ) : null}
          </div>
          {emb?.public_url ? (
            <p className="text-xs text-foreground">
              Live at <code className="font-mono">{emb.public_url}</code>
            </p>
          ) : emb?.error ? (
            <p className="text-xs text-destructive">{emb.error}</p>
          ) : (
            <p className="text-xs text-muted-foreground">
              No Tailscale installation required. Sign in once in your browser to get a permanent HTTPS address.
            </p>
          )}
        </div>
      ) : null}

      {mode === "system-tailscale" ? (
        <div className="space-y-2.5">
          <p className="text-xs text-muted-foreground">
            {sysTS?.installed
              ? sysTS.logged_in
                ? `Detected system Tailscale (${sysTS.dns_name}).${sysTS.funnel_active ? " Funnel is active." : ""}`
                : sysTS.detail || "Tailscale CLI found, but not logged in."
              : "No system Tailscale CLI found on PATH. Switch to Built-in Tailscale for zero-install hosting."}
          </p>
          <div className="flex flex-wrap items-center gap-2">
            <Input
              aria-label="Public HTTPS URL"
              value={publicUrl}
              onChange={(e) => setPublicUrl(e.target.value)}
              placeholder="https://your-host.tailnet.ts.net"
              className="min-w-[220px] flex-1"
            />
            {sysTS?.logged_in ? (
              <Button variant="outline" size="sm" disabled={busy} onClick={enableSystemFunnel}>
                Enable Funnel
              </Button>
            ) : null}
          </div>
        </div>
      ) : null}

      {mode === "domain" ? (
        <div className="space-y-2">
          <Input
            aria-label="Custom domain"
            value={domain}
            onChange={(e) => setDomain(e.target.value)}
            placeholder="agu.example.com"
            className="w-full sm:w-72"
          />
          <p className="text-xs text-muted-foreground">
            Obtains a free Let&apos;s Encrypt certificate automatically inside agu (ports 80 and 443 must reach this host).
          </p>
        </div>
      ) : null}

      {activeUrl ? (
        <div className="space-y-2 pt-1">
          <div className="flex flex-wrap items-center gap-2">
            <Button variant="outline" size="xs" disabled={busy} onClick={testPing}>
              Test HTTPS
            </Button>
            <Button variant="outline" size="xs" disabled={busy} onClick={verifyOpds}>
              Verify OPDS
            </Button>
            <Button variant="outline" size="xs" disabled={busy} onClick={loadLinks}>
              Show reader links
            </Button>
            <Button variant="ghost" size="xs" onClick={() => void refreshStatus()}>
              <RefreshCw className="size-3" aria-hidden="true" />
              Scan USB Kobo
            </Button>
          </div>
          {pingNote || opdsNote ? (
            <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-xs">
              {pingNote ? (
                <span className={pingNote.ok ? "text-foreground" : "text-destructive"}>
                  HTTPS: {pingNote.text}
                </span>
              ) : null}
              {opdsNote ? (
                <span className={opdsNote.ok ? "text-foreground" : "text-destructive"}>
                  OPDS: {opdsNote.text}
                </span>
              ) : null}
            </div>
          ) : null}
        </div>
      ) : null}

      {links?.ok ? (
        <div className="divide-y divide-border rounded-lg border border-border bg-background text-xs">
          {links.opds_url ? (
            <div className="flex flex-wrap items-center justify-between gap-2 p-3">
              <div className="space-y-0.5">
                <div className="font-medium text-foreground">OPDS 1.2 catalog</div>
                <p className="text-muted-foreground">KOReader, PocketBook, Boox, Readest, and OPDS apps.</p>
              </div>
              <Button variant="outline" size="xs" onClick={() => copyValue(links.opds_url || "", "Copied OPDS URL")}>
                <Copy className="size-3" aria-hidden="true" />
                Copy OPDS URL
              </Button>
            </div>
          ) : null}

          {links.shelf_url ? (
            <div className="flex flex-wrap items-center justify-between gap-2 p-3">
              <div className="space-y-0.5">
                <div className="font-medium text-foreground">Web shelf &amp; direct EPUB</div>
                <p className="text-muted-foreground">Any browser, Xteink, reMarkable, Supernote, or manual download.</p>
              </div>
              <div className="flex flex-wrap items-center gap-1.5">
                <Button variant="outline" size="xs" onClick={() => copyValue(links.shelf_url || "", "Copied web shelf URL")}>
                  <Copy className="size-3" aria-hidden="true" />
                  Copy shelf URL
                </Button>
                {links.latest_epub_url ? (
                  <Button variant="ghost" size="xs" onClick={() => copyValue(links.latest_epub_url || "", "Copied latest EPUB URL")}>
                    <Copy className="size-3" aria-hidden="true" />
                    Latest .epub
                  </Button>
                ) : null}
              </div>
            </div>
          ) : null}

          {links.snippet ? (
            <div className="space-y-2 p-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="space-y-0.5">
                  <div className="font-medium text-foreground">Kobo (stock Nickel)</div>
                  <p className="text-muted-foreground">Paste into [OneStoreServices] in Kobo eReader.conf.</p>
                </div>
                <Button
                  variant="outline"
                  size="xs"
                  onClick={() => copyValue(links.snippet || "", "Copied Kobo config snippet")}
                >
                  <Copy className="size-3" aria-hidden="true" />
                  Copy Kobo snippet
                </Button>
              </div>
              <pre className="overflow-x-auto font-mono text-[11px] leading-relaxed text-muted-foreground">
                {links.snippet}
              </pre>
            </div>
          ) : null}
        </div>
      ) : null}

      {devices.length > 0 && activeUrl ? (
        <div className="space-y-2 rounded-lg border border-border bg-background p-3.5 text-xs">
          <div className="flex items-center gap-1.5 font-medium text-foreground">
            <Usb className="size-3.5" aria-hidden="true" />
            <span>Kobo detected over USB</span>
          </div>
          {devices.map((dev) => (
            <div key={dev.config_path} className="space-y-2">
              <p className="truncate font-mono text-[11px] text-muted-foreground">{dev.config_path}</p>
              <div className="flex items-center gap-2">
                <Checkbox
                  id="confirm-kobo-pair"
                  checked={confirmPair}
                  onCheckedChange={(v) => setConfirmPair(Boolean(v))}
                />
                <Label htmlFor="confirm-kobo-pair" className="cursor-pointer text-xs font-normal text-muted-foreground">
                  Create a timestamped backup first and update only [OneStoreServices]
                </Label>
              </div>
              <Button
                variant="outline"
                size="xs"
                disabled={!confirmPair || busy}
                onClick={() => void pairKoboDevice(dev.config_path)}
              >
                Backup &amp; pair Kobo
              </Button>
            </div>
          ))}
        </div>
      ) : null}

      <div className="flex flex-wrap items-end justify-between gap-3 border-t border-border pt-3.5">
        <div className="flex items-center gap-2">
          <Label htmlFor="morning-time-input" className="text-xs font-normal text-muted-foreground">
            Daily build time
          </Label>
          <Input
            id="morning-time-input"
            value={morningTime}
            onChange={(e) => setMorningTime(e.target.value)}
            placeholder="06:30"
            className="w-24"
          />
        </div>
        <div className="flex items-center gap-2">
          {serviceNote ? (
            <span className="inline-flex items-center gap-1 text-xs text-foreground">
              <Check className="size-3 text-success" aria-hidden="true" />
              {serviceNote}
            </span>
          ) : null}
          <Button variant="outline" size="sm" disabled={busy} onClick={installService}>
            Install background service
          </Button>
        </div>
      </div>
    </div>
  );
}
