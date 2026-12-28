package main

import (
	"bufio"
	"crypto/ecdh"
	"crypto/rand"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net"
	"net/http"
	"net/netip"
	"net/url"
	"os"
	"sort"
	"strings"
	"sync"
	"sync/atomic"
	"time"

	"golang.org/x/sys/windows"
	"golang.zx2c4.com/wireguard/conn"
	"golang.zx2c4.com/wireguard/device"
	"golang.zx2c4.com/wireguard/tun"
	"golang.zx2c4.com/wireguard/tun/netstack"
)

type key struct{ private, public string }

func newKey() key {
	private := must(ecdh.X25519().GenerateKey(rand.Reader))
	encode := base64.StdEncoding.EncodeToString
	return key{encode(private.Bytes()), encode(private.PublicKey().Bytes())}
}

var pcKey = newKey()

func toHex(text string) string {
	return hex.EncodeToString(must(base64.StdEncoding.DecodeString(text)))
}

func toBase64(text string) string {
	return base64.StdEncoding.EncodeToString(must(hex.DecodeString(text)))
}

// A computer inside this program, with its own WireGuard and network.
type node struct {
	key
	device  *device.Device
	net     *netstack.Net
	port    int
	control string // Where actAsWg sends commands.
	proxy   string // Leads to the gateway's service, through the tunnel.

	blocked   atomic.Bool  // Only the gateway can be reached.
	forwarded atomic.Int64 // Packets from one client to another.
	group     atomic.Bool  // The two clients are in the same group.
	silent    atomic.Bool  // The gateway's service does not answer.
}

func network(lan netip.Addr) (gateway, other *node) {
	gateway = &node{key: newKey(), port: 51820}
	other = &node{key: newKey(), port: 40003}
	gateway.group.Store(true)

	inner, stack, err := netstack.CreateNetTUN([]netip.Addr{netip.MustParseAddr(gatewayIP)}, nil, 1420)
	check(err)
	gateway.net = stack
	gateway.start(newRouter(inner, &gateway.forwarded), &blockable{Bind: conn.NewDefaultBind()})
	check(gateway.device.IpcSet(fmt.Sprintf(
		"public_key=%s\nallowed_ip=%s/32\npublic_key=%s\nallowed_ip=%s/32\n",
		toHex(pcKey.public), pcIP, toHex(other.public), otherIP)))
	go gateway.answerQuestions()

	inner, stack, err = netstack.CreateNetTUN([]netip.Addr{netip.MustParseAddr(otherIP)}, nil, 1420)
	check(err)
	other.net = stack
	other.start(inner, &blockable{conn.NewDefaultBind(), &other.blocked, uint16(gateway.port)})
	check(other.device.IpcSet(fmt.Sprintf(
		"public_key=%s\nallowed_ip=10.77.0.0/24\nendpoint=%s:%d\npersistent_keepalive_interval=25\n",
		toHex(gateway.public), lan, gateway.port)))
	go answer(must(stack.ListenUDPAddrPort(netip.MustParseAddrPort(otherIP + ":9"))))
	other.serveControl()
	other.serveProxy()
	return gateway, other
}

func (n *node) start(tunnel tun.Device, bind conn.Bind) {
	n.device = device.NewDevice(tunnel, bind, device.NewLogger(device.LogLevelError, ""))
	check(n.device.IpcSet(fmt.Sprintf("private_key=%s\nlisten_port=%d\n", toHex(n.private), n.port)))
	check(n.device.Up())
}

// --- the gateway --------------------------------------------------------------

// Sends packets for other addresses back into WireGuard, and counts them.
type router struct {
	tun.Device
	packets   chan []byte
	forwarded *atomic.Int64
}

func newRouter(inner tun.Device, forwarded *atomic.Int64) *router {
	r := &router{inner, make(chan []byte, 1024), forwarded}
	go func() {
		for {
			buffer, sizes := make([]byte, 2000), []int{0}
			if _, err := inner.Read([][]byte{buffer}, sizes, 0); err != nil {
				return
			}
			r.packets <- buffer[:sizes[0]]
		}
	}()
	return r
}

func (r *router) BatchSize() int { return 1 }

func (r *router) Read(buffers [][]byte, sizes []int, offset int) (int, error) {
	packet, ok := <-r.packets
	if !ok {
		return 0, os.ErrClosed
	}
	sizes[0] = copy(buffers[0][offset:], packet)
	return 1, nil
}

func (r *router) Write(buffers [][]byte, offset int) (int, error) {
	for _, buffer := range buffers {
		packet := buffer[offset:]
		if len(packet) >= 20 && netip.AddrFrom4([4]byte(packet[16:20])).String() != gatewayIP {
			r.forwarded.Add(1)
			r.packets <- append([]byte(nil), packet...)
		} else if _, err := r.Device.Write([][]byte{buffer}, offset); err != nil {
			return 0, err
		}
	}
	return len(buffers), nil
}

type peer struct {
	endpoint, received, sent, handshake, keepalive string
	allowed                                        []string
}

func (n *node) peers() map[string]*peer {
	found := map[string]*peer{}
	var current *peer
	for _, line := range strings.Split(must(n.device.IpcGet()), "\n") {
		name, value, _ := strings.Cut(line, "=")
		switch name {
		case "public_key":
			current = &peer{endpoint: "(none)"}
			found[toBase64(value)] = current
		case "endpoint":
			current.endpoint = value
		case "allowed_ip":
			current.allowed = append(current.allowed, value)
		case "rx_bytes":
			current.received = value
		case "tx_bytes":
			current.sent = value
		case "last_handshake_time_sec":
			current.handshake = value
		}
	}
	return found
}

// Answers like "veilrelay direct". The real one runs only on Linux.
func (n *node) answerQuestions() {
	type report struct {
		time  time.Time
		Local []string
		Heard []string
	}
	keys := map[string]string{pcIP: pcKey.public}
	var lock sync.Mutex
	reports := map[string]report{}
	var switchAt time.Time
	hears := func(one, other string) bool {
		for _, key := range reports[one].Heard {
			if key == other {
				return true
			}
		}
		return false
	}
	handle := func(connection net.Conn) {
		defer connection.Close()
		connection.SetDeadline(time.Now().Add(5 * time.Second))
		line, err := bufio.NewReader(connection).ReadBytes('\n')
		question := report{time: time.Now()}
		if err != nil || json.Unmarshal(line, &question) != nil || n.silent.Load() {
			return
		}
		lock.Lock()
		defer lock.Unlock()
		peers := n.peers()
		for key, peer := range peers {
			if peer.allowed[0] == otherIP+"/32" {
				keys[otherIP] = key
			}
		}
		source, other := pcIP, otherIP
		if connection.RemoteAddr().(*net.TCPAddr).IP.String() == otherIP {
			source, other = otherIP, pcIP
		}
		me, you := keys[source], keys[other]
		reports[me] = question
		devices := []any{}
		if n.group.Load() && time.Since(reports[you].time) < 8*time.Second {
			var directIn any
			if hears(me, you) && hears(you, me) {
				if switchAt.IsZero() {
					switchAt = time.Now().Add(4 * time.Second)
				}
				directIn = max(0, time.Until(switchAt).Seconds())
			} else {
				switchAt = time.Time{}
			}
			devices = append(devices, map[string]any{
				"key": you, "addresses": []string{other + "/32"}, "direct_in": directIn,
				"endpoints": append(reports[you].Local, peers[you].endpoint),
			})
		} else {
			switchAt = time.Time{}
		}
		text := must(json.Marshal(map[string]any{"version": 1, "interval": 2, "devices": devices}))
		connection.Write(append(text, '\n'))
	}
	listener := must(n.net.ListenTCPAddrPort(netip.MustParseAddrPort(gatewayIP + ":7765")))
	for {
		go handle(must(listener.Accept()))
	}
}

// --- the other PC -------------------------------------------------------------

// A network connection that can lose everything except the gateway. It also
// ignores the errors that Windows reports when a port is closed, such as during
// a restart of the tunnel. wireguard-go would stop to receive.
type blockable struct {
	conn.Bind
	blocked *atomic.Bool
	gateway uint16
}

func (b *blockable) allows(endpoint conn.Endpoint) bool {
	return b.blocked == nil || !b.blocked.Load() || netip.MustParseAddrPort(endpoint.DstToString()).Port() == b.gateway
}

func (b *blockable) Send(buffers [][]byte, endpoint conn.Endpoint) error {
	if !b.allows(endpoint) {
		return nil
	}
	return b.Bind.Send(buffers, endpoint)
}

func (b *blockable) Open(port uint16) ([]conn.ReceiveFunc, uint16, error) {
	functions, port, err := b.Bind.Open(port)
	for i, receive := range functions {
		functions[i] = func(packets [][]byte, sizes []int, endpoints []conn.Endpoint) (int, error) {
			n, err := receive(packets, sizes, endpoints)
			if errors.Is(err, windows.WSAECONNRESET) || errors.Is(err, windows.WSAENETRESET) {
				return 0, nil
			}
			if err != nil {
				return n, err
			}
			for j := range n {
				if endpoints[j] != nil && !b.allows(endpoints[j]) {
					sizes[j] = 0
				}
			}
			return n, nil
		}
	}
	return functions, port, err
}

func (n *node) show(what string) string {
	var lines []string
	for key, peer := range n.peers() {
		value := map[string]string{
			"allowed-ips":       strings.Join(peer.allowed, " "),
			"transfer":          peer.received + "\t" + peer.sent,
			"latest-handshakes": peer.handshake,
			"endpoints":         peer.endpoint,
		}[what]
		if value == "" {
			value = "(none)"
		}
		lines = append(lines, key+"\t"+value+"\n")
	}
	sort.Strings(lines)
	return strings.Join(lines, "")
}

// The part of "wg set" that the agent uses.
func (n *node) set(words ...string) {
	var text strings.Builder
	for i := 0; i < len(words); i++ {
		if words[i] == "remove" {
			text.WriteString("remove=true\n")
			continue
		}
		name, value := words[i], words[i+1]
		i++
		switch name {
		case "peer":
			fmt.Fprintf(&text, "public_key=%s\n", toHex(value))
		case "endpoint":
			fmt.Fprintf(&text, "endpoint=%s\n", value)
		case "persistent-keepalive":
			fmt.Fprintf(&text, "persistent_keepalive_interval=%s\n", strings.Replace(value, "off", "0", 1))
		case "allowed-ips":
			text.WriteString("replace_allowed_ips=true\n")
			for _, address := range strings.Split(value, ",") {
				if address != "" {
					fmt.Fprintf(&text, "allowed_ip=%s/32\n", strings.TrimSuffix(address, "/32"))
				}
			}
		default:
			panic(name)
		}
	}
	check(n.device.IpcSet(text.String()))
}

func (n *node) serveControl() {
	listener := must(net.Listen("tcp", "127.0.0.1:0"))
	n.control = "http://" + listener.Addr().String()
	go http.Serve(listener, http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		words := r.URL.Query()["word"]
		if words[0] == "set" {
			n.set(words[2:]...)
		} else {
			io.WriteString(w, n.show(words[2]))
		}
	}))
}

// The agent of the other PC runs this program in place of wg.exe.
func actAsWg(address string, words []string) int {
	reply, err := http.Get(address + "?" + url.Values{"word": words}.Encode())
	if err != nil || reply.StatusCode != http.StatusOK {
		fmt.Fprintln(os.Stderr, err)
		return 1
	}
	io.Copy(os.Stdout, reply.Body)
	return 0
}

func (n *node) serveProxy() {
	listener := must(net.Listen("tcp", "127.0.0.1:0"))
	n.proxy = listener.Addr().String()
	go func() {
		for {
			local := must(listener.Accept())
			go func() {
				defer local.Close()
				remote, err := n.net.Dial("tcp", gatewayIP+":7765")
				if err != nil {
					return
				}
				defer remote.Close()
				go io.Copy(remote, local)
				io.Copy(local, remote)
			}()
		}
	}()
}
