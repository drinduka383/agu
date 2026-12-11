// Package netguard enforces SSRF protections (blocking loopback, RFC1918,
// link-local, CGNAT/Tailscale, NAT64, IPv4-mapped/6to4/Teredo, and non-standard
// IPv4 numeric literals) and provides bounded HTTP downloads with safe redirects.
package netguard

import (
	"context"
	"encoding/binary"
	"errors"
	"fmt"
	"io"
	"net"
	"net/http"
	"net/netip"
	"net/url"
	"strconv"
	"strings"
	"time"
)

const MaxRedirects = 5

var (
	nat64Prefix  = netip.MustParsePrefix("64:ff9b::/96")
	cgnatPrefix  = netip.MustParsePrefix("100.64.0.0/10")
	benchPrefix  = netip.MustParsePrefix("198.18.0.0/15")
	testNet1     = netip.MustParsePrefix("192.0.2.0/24")
	testNet2     = netip.MustParsePrefix("198.51.100.0/24")
	testNet3     = netip.MustParsePrefix("203.0.113.0/24")
	docV6Prefix  = netip.MustParsePrefix("2001:db8::/32")
	sixToFourPfx = netip.MustParsePrefix("2002::/16")
	teredoPrefix = netip.MustParsePrefix("2001::/32")
)

// parseIPLiteral parses standard IPv4/IPv6 plus legacy inet_aton forms
// (e.g. 127.1, 0x7f000001, 2130706433, 0177.0.0.1).
func parseIPLiteral(raw string) (netip.Addr, bool) {
	cleaned := strings.Trim(raw, "[]")
	if zone := strings.IndexByte(cleaned, '%'); zone >= 0 {
		cleaned = cleaned[:zone]
	}
	if addr, err := netip.ParseAddr(cleaned); err == nil {
		return addr, true
	}
	// Legacy dotted/hex/octal/integer IPv4 forms accepted by OS resolvers.
	parts := strings.Split(cleaned, ".")
	if len(parts) < 1 || len(parts) > 4 {
		return netip.Addr{}, false
	}
	vals := make([]uint64, len(parts))
	for i, p := range parts {
		if p == "" {
			return netip.Addr{}, false
		}
		v, err := strconv.ParseUint(p, 0, 32)
		if err != nil {
			return netip.Addr{}, false
		}
		vals[i] = v
	}
	var ip uint32
	switch len(vals) {
	case 1:
		ip = uint32(vals[0])
	case 2:
		if vals[0] > 0xff || vals[1] > 0xffffff {
			return netip.Addr{}, false
		}
		ip = uint32(vals[0]<<24 | vals[1])
	case 3:
		if vals[0] > 0xff || vals[1] > 0xff || vals[2] > 0xffff {
			return netip.Addr{}, false
		}
		ip = uint32(vals[0]<<24 | vals[1]<<16 | vals[2])
	case 4:
		if vals[0] > 0xff || vals[1] > 0xff || vals[2] > 0xff || vals[3] > 0xff {
			return netip.Addr{}, false
		}
		ip = uint32(vals[0]<<24 | vals[1]<<16 | vals[2]<<8 | vals[3])
	}
	var b [4]byte
	binary.BigEndian.PutUint32(b[:], ip)
	return netip.AddrFrom4(b), true
}

// IsNonPublicAddr reports whether an IP address is private, loopback, link-local,
// CGNAT/Tailscale, multicast, reserved, or wraps a non-public IPv4 address.
func IsNonPublicAddr(addr netip.Addr) bool {
	if !addr.IsValid() {
		return true
	}
	if addr.Is4In6() {
		addr = addr.Unmap()
	}
	if addr.Is6() {
		b := addr.As16()
		if nat64Prefix.Contains(addr) {
			var v4 [4]byte
			copy(v4[:], b[12:16])
			if IsNonPublicAddr(netip.AddrFrom4(v4)) {
				return true
			}
		}
		if sixToFourPfx.Contains(addr) {
			var v4 [4]byte
			copy(v4[:], b[2:6])
			if IsNonPublicAddr(netip.AddrFrom4(v4)) {
				return true
			}
		}
		if teredoPrefix.Contains(addr) {
			var v4 [4]byte
			for i := 0; i < 4; i++ {
				v4[i] = ^b[12+i]
			}
			if IsNonPublicAddr(netip.AddrFrom4(v4)) {
				return true
			}
		}
		if docV6Prefix.Contains(addr) {
			return true
		}
	} else {
		if cgnatPrefix.Contains(addr) || benchPrefix.Contains(addr) ||
			testNet1.Contains(addr) || testNet2.Contains(addr) || testNet3.Contains(addr) ||
			addr.As4()[0] == 0 || addr.As4()[0] >= 240 {
			return true
		}
	}
	return addr.IsPrivate() || addr.IsLoopback() || addr.IsLinkLocalUnicast() ||
		addr.IsLinkLocalMulticast() || addr.IsMulticast() || addr.IsUnspecified() ||
		addr.IsInterfaceLocalMulticast() || !addr.IsGlobalUnicast()
}

// IsNonPublicIP reports whether a raw IP string is non-public.
func IsNonPublicIP(raw string) bool {
	addr, ok := parseIPLiteral(raw)
	if !ok {
		return false
	}
	return IsNonPublicAddr(addr)
}

// ValidatePublicURL verifies an HTTP(S) URL has no credentials and targets a public host.
func ValidatePublicURL(raw string, allowPrivate, checkDNS bool) (string, error) {
	cleaned := strings.TrimSpace(raw)
	u, err := url.Parse(cleaned)
	if err != nil {
		return "", fmt.Errorf("invalid URL: %w", err)
	}
	scheme := strings.ToLower(u.Scheme)
	if scheme != "http" && scheme != "https" {
		if scheme == "" {
			scheme = "missing"
		}
		return "", fmt.Errorf("unsupported URL scheme: %s", scheme)
	}
	if u.User != nil {
		return "", errors.New("URL credentials are not allowed")
	}
	host := strings.TrimRight(strings.ToLower(strings.TrimSpace(u.Hostname())), ".")
	if host == "" {
		return "", errors.New("URL must include a hostname")
	}
	if !allowPrivate {
		if host == "localhost" || strings.HasSuffix(host, ".localhost") ||
			strings.HasSuffix(host, ".local") || strings.HasSuffix(host, ".internal") {
			return "", fmt.Errorf("refusing request to local host: %s", host)
		}
		if IsNonPublicIP(host) {
			return "", fmt.Errorf("refusing request to non-public address: %s", host)
		}
		if checkDNS {
			addrs, err := net.DefaultResolver.LookupNetIP(context.Background(), "ip", host)
			if err == nil {
				for _, addr := range addrs {
					if IsNonPublicAddr(addr) {
						return "", fmt.Errorf("refusing request resolving to non-public address: %s", host)
					}
				}
			}
		}
	}
	return cleaned, nil
}

// NewPublicClient builds an HTTP client that rejects non-public IPs at dial time
// (preventing DNS rebinding) and disables automatic redirects so FetchBytes validates each hop.
func NewPublicClient(connectTimeout, readTimeout time.Duration, allowPrivate bool) *http.Client {
	dialer := &net.Dialer{Timeout: connectTimeout, KeepAlive: 30 * time.Second}
	transport := &http.Transport{
		Proxy:               http.ProxyFromEnvironment,
		MaxIdleConns:        16,
		IdleConnTimeout:     60 * time.Second,
		TLSHandshakeTimeout: connectTimeout,
		DialContext: func(ctx context.Context, network, addr string) (net.Conn, error) {
			if allowPrivate {
				return dialer.DialContext(ctx, network, addr)
			}
			host, port, err := net.SplitHostPort(addr)
			if err != nil {
				return nil, err
			}
			if ip, ok := parseIPLiteral(host); ok {
				if IsNonPublicAddr(ip) {
					return nil, fmt.Errorf("refusing connection to non-public address: %s", host)
				}
				return dialer.DialContext(ctx, network, net.JoinHostPort(ip.String(), port))
			}
			ips, err := net.DefaultResolver.LookupNetIP(ctx, "ip", host)
			if err != nil {
				return nil, err
			}
			var lastErr error
			for _, ip := range ips {
				if IsNonPublicAddr(ip) {
					return nil, fmt.Errorf("refusing connection resolving to non-public address: %s", host)
				}
				conn, err := dialer.DialContext(ctx, network, net.JoinHostPort(ip.String(), port))
				if err == nil {
					return conn, nil
				}
				lastErr = err
			}
			if lastErr != nil {
				return nil, lastErr
			}
			return nil, fmt.Errorf("no public addresses found for %s", host)
		},
	}
	return &http.Client{
		Transport: transport,
		Timeout:   connectTimeout + readTimeout,
		CheckRedirect: func(*http.Request, []*http.Request) error {
			return http.ErrUseLastResponse
		},
	}
}

// StatusError represents a non-2xx HTTP status response.
type StatusError struct {
	Code int
}

func (e *StatusError) Error() string { return fmt.Sprintf("HTTP %d", e.Code) }

// FetchOptions controls bounded HTTP retrieval.
type FetchOptions struct {
	MaxBytes        int64
	Headers         map[string]string
	FollowRedirects bool
	AllowPrivate    bool
	UserAgent       string
}

// FetchBytes downloads up to opts.MaxBytes validating every redirect hop against SSRF.
func FetchBytes(ctx context.Context, client *http.Client, rawURL string, opts FetchOptions) ([]byte, http.Header, int, error) {
	if opts.MaxBytes <= 0 {
		opts.MaxBytes = 5_000_000
	}
	current := rawURL
	headers := make(map[string]string, len(opts.Headers)+1)
	for k, v := range opts.Headers {
		headers[k] = v
	}
	if opts.UserAgent != "" && headers["User-Agent"] == "" {
		headers["User-Agent"] = opts.UserAgent
	}

	for hop := 0; hop <= MaxRedirects; hop++ {
		validated, err := ValidatePublicURL(current, opts.AllowPrivate, false)
		if err != nil {
			return nil, nil, 0, err
		}
		req, err := http.NewRequestWithContext(ctx, http.MethodGet, validated, nil)
		if err != nil {
			return nil, nil, 0, err
		}
		for k, v := range headers {
			req.Header.Set(k, v)
		}
		resp, err := client.Do(req)
		if err != nil {
			return nil, nil, 0, err
		}
		isRedirect := resp.StatusCode == 301 || resp.StatusCode == 302 || resp.StatusCode == 303 || resp.StatusCode == 307 || resp.StatusCode == 308
		if opts.FollowRedirects && isRedirect {
			loc := strings.TrimSpace(resp.Header.Get("Location"))
			resp.Body.Close()
			if loc != "" {
				baseU, _ := url.Parse(validated)
				nextU, err := baseU.Parse(loc)
				if err != nil {
					return nil, nil, 0, err
				}
				if !strings.EqualFold(baseU.Scheme, nextU.Scheme) || !strings.EqualFold(baseU.Host, nextU.Host) {
					for k := range headers {
						lk := strings.ToLower(k)
						if lk == "authorization" || lk == "cookie" || lk == "if-none-match" || lk == "if-modified-since" {
							delete(headers, k)
						}
					}
				}
				current = nextU.String()
				continue
			}
		}
		if resp.StatusCode == http.StatusNotModified {
			resp.Body.Close()
			return nil, resp.Header, http.StatusNotModified, nil
		}
		if resp.StatusCode < 200 || resp.StatusCode >= 300 {
			resp.Body.Close()
			return nil, resp.Header, resp.StatusCode, &StatusError{Code: resp.StatusCode}
		}
		if resp.ContentLength > opts.MaxBytes {
			resp.Body.Close()
			return nil, resp.Header, resp.StatusCode, fmt.Errorf("response exceeded %d bytes", opts.MaxBytes)
		}
		limited := io.LimitReader(resp.Body, opts.MaxBytes+1)
		body, readErr := io.ReadAll(limited)
		resp.Body.Close()
		if readErr != nil {
			return nil, resp.Header, resp.StatusCode, readErr
		}
		if int64(len(body)) > opts.MaxBytes {
			return nil, resp.Header, resp.StatusCode, fmt.Errorf("response exceeded %d bytes", opts.MaxBytes)
		}
		return body, resp.Header, resp.StatusCode, nil
	}
	return nil, nil, 0, fmt.Errorf("exceeded %d HTTP redirects", MaxRedirects)
}

// SafeError formats an error without leaking URL query parameters, bearer tokens, or credentials.
func SafeError(err error) string {
	if err == nil {
		return ""
	}
	var st *StatusError
	if errors.As(err, &st) {
		return st.Error()
	}
	msg := err.Error()
	// Strip query strings from any embedded URLs
	var out strings.Builder
	for i := 0; i < len(msg); {
		if strings.HasPrefix(msg[i:], "http://") || strings.HasPrefix(msg[i:], "https://") {
			end := i
			for end < len(msg) && msg[end] != ' ' && msg[end] != '"' && msg[end] != '\'' && msg[end] != ')' && msg[end] != ']' {
				end++
			}
			raw := msg[i:end]
			if u, perr := url.Parse(raw); perr == nil {
				u.RawQuery = ""
				u.User = nil
				if strings.Contains(u.Path, "/kobo/") {
					u.Path = "/kobo/<redacted>"
				}
				out.WriteString(u.String())
			} else {
				out.WriteString("<url>")
			}
			i = end
			continue
		}
		out.WriteByte(msg[i])
		i++
	}
	return out.String()
}
