// Tests veil-direct on Windows with the real WireGuard app.
//
// Run it only on a machine that can be thrown away, such as a GitHub runner:
// it installs tunnels and changes network settings. One machine is enough:
//
//	pc       a real tunnel of the WireGuard app, with the real service
//	other    another PC of the group, inside this program (wireguard-go)
//	gateway  forwards packets, counts them, and answers like Relay
//
// The other PC and the gateway do not use the network settings of Windows, so
// traffic between them and the pc really goes through its tunnel.
package main

import (
	"fmt"
	"log"
	"net"
	"net/netip"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"sync/atomic"
	"time"
)

const (
	tunnel    = "veiltest"
	gatewayIP = "10.77.0.1"
	pcIP      = "10.77.0.2"
	otherIP   = "10.77.0.3"
	service   = "VeilDirect"
)

var wgProgram = filepath.Join(os.Getenv("ProgramFiles"), "WireGuard", "wg.exe")
var wireguardProgram = filepath.Join(os.Getenv("ProgramFiles"), "WireGuard", "wireguard.exe")

func must[T any](value T, err error) T {
	check(err)
	return value
}

func check(err error) {
	if err != nil {
		panic(err)
	}
}

func run(program string, arguments ...string) string {
	output, err := exec.Command(program, arguments...).CombinedOutput()
	if err != nil {
		panic(fmt.Sprintf("%s %v: %v\n%s", program, arguments, err, output))
	}
	return strings.TrimSpace(string(output))
}

func powershell(command string) string {
	return run("powershell", "-NoProfile", "-NonInteractive", "-Command",
		"$ErrorActionPreference = 'Stop'; "+command)
}

func expect(condition bool, what string) {
	if !condition {
		panic("failed: " + what)
	}
	log.Print("ok: ", what)
}

func waitFor(limit time.Duration, what string, condition func() bool) {
	started := time.Now()
	for !condition() {
		if time.Since(started) > limit {
			panic(fmt.Sprintf("timed out after %v: %s", limit, what))
		}
		time.Sleep(100 * time.Millisecond)
	}
	log.Printf("ok after %.1f s: %s", time.Since(started).Seconds(), what)
}

type test struct {
	lan      netip.Addr
	gateway  *node
	other    *node
	agent    *exec.Cmd
	program  string
	example  string
	folder   string
	received atomic.Int64 // Packets for the address of the home network.
}

// Whether the pc and the other one reach each other, and whether any of it
// went through the gateway.
func (t *test) reach() (works, relayed bool) {
	before := t.gateway.forwarded.Load()
	one := echo(func() (net.Conn, error) { return net.Dial("udp", otherIP+":9") })
	two := echo(func() (net.Conn, error) { return t.other.net.Dial("udp", pcIP+":9") })
	return one && two, t.gateway.forwarded.Load() != before
}

func (t *test) direct() bool {
	works, relayed := t.reach()
	return works && !relayed
}

func (t *test) relayed() bool {
	works, relayed := t.reach()
	return works && relayed
}

func echo(dial func() (net.Conn, error)) bool {
	connection, err := dial()
	if err != nil {
		return false
	}
	defer connection.Close()
	connection.SetDeadline(time.Now().Add(time.Second))
	if _, err := connection.Write([]byte("x")); err != nil {
		return false
	}
	_, err = connection.Read(make([]byte, 9))
	return err == nil
}

func answer(connection net.PacketConn) {
	buffer := make([]byte, 99)
	for {
		n, from, err := connection.ReadFrom(buffer)
		if err != nil {
			return
		}
		connection.WriteTo(buffer[:n], from)
	}
}

// The longest time without an answer from the other PC, until stopped.
func (t *test) watch() (stop func() time.Duration) {
	connection := must(net.Dial("udp", otherIP+":9"))
	done := make(chan time.Duration)
	var stopping atomic.Bool
	go func() {
		for !stopping.Load() {
			connection.Write([]byte("x"))
			time.Sleep(20 * time.Millisecond)
		}
	}()
	go func() {
		last, longest := time.Now(), time.Duration(0)
		for !stopping.Load() {
			connection.SetReadDeadline(time.Now().Add(100 * time.Millisecond))
			_, err := connection.Read(make([]byte, 9))
			longest = max(longest, time.Since(last))
			if err == nil {
				last = time.Now()
			}
		}
		connection.Close()
		done <- longest
	}()
	return func() time.Duration {
		stopping.Store(true)
		return <-done
	}
}

func (t *test) peers() string {
	return run(wgProgram, "show", tunnel, "allowed-ips")
}

func (t *test) onlyGateway() bool {
	peers := t.peers()
	return strings.HasPrefix(peers, t.gateway.public) && !strings.Contains(peers, "\n")
}

func (t *test) startTunnel(allowed string) {
	config := fmt.Sprintf(`[Interface]
PrivateKey = %s
Address = %s/32

[Peer]
PublicKey = %s
AllowedIPs = %s
Endpoint = %s:%d
PersistentKeepalive = 25
`, pcKey.private, pcIP, t.gateway.public, allowed, t.lan, t.gateway.port)
	file := filepath.Join(t.folder, tunnel+".conf")
	check(os.WriteFile(file, []byte(config), 0o600))
	run(wireguardProgram, "/installtunnelservice", file)
	waitFor(30*time.Second, "the tunnel works over the gateway", t.relayed)
}

func (t *test) stopTunnel() {
	run(wireguardProgram, "/uninstalltunnelservice", tunnel)
	waitFor(20*time.Second, "the tunnel is gone", func() bool {
		return exec.Command(wgProgram, "show", tunnel, "listen-port").Run() != nil
	})
}

func (t *test) startAgent() {
	log := must(os.OpenFile(filepath.Join(t.folder, "other.log"), os.O_APPEND|os.O_CREATE|os.O_WRONLY, 0o600))
	t.agent = exec.Command(t.example, must(os.Executable()), "other", gatewayIP, otherIP,
		fmt.Sprintf("%s:%d", t.lan, t.other.port), t.other.proxy,
		filepath.Join(t.folder, "other.json"))
	t.agent.Env = append(os.Environ(), "VEIL_TEST_WG="+t.other.control)
	t.agent.Stdout, t.agent.Stderr = log, log
	check(t.agent.Start())
}

func (t *test) stopAgent() {
	t.agent.Process.Kill()
	t.agent.Wait()
}

func (t *test) serviceID() string {
	return powershell("(Get-CimInstance Win32_Service -Filter \"Name='" + service + "'\").ProcessId")
}

func (t *test) all() {
	t.startTunnel("10.77.0.0/24")
	t.startAgent()
	time.Sleep(3 * time.Second)
	expect(t.relayed() && !strings.Contains(t.other.show("allowed-ips"), pcKey.public),
		"nobody hears about a PC that did not turn it on")

	refused := exec.Command(t.program, "enable")
	refused.Stdin = strings.NewReader("no\n")
	output, err := refused.CombinedOutput()
	expect(err != nil && strings.Contains(string(output), "home\n") &&
		exec.Command("sc.exe", "query", service).Run() != nil, "it asks first, and no means no")

	stop := t.watch()
	log.Print(run(t.program, "enable", "--yes"))
	waitFor(60*time.Second, "a direct path", t.direct)
	gap := stop()
	log.Printf("longest gap while switching: %v", gap)
	expect(gap < time.Second, "switching is hardly noticeable")
	expect(strings.Contains(run(t.program, "status"), otherIP+": direct"), "the status says so")
	expect(strings.Contains(t.peers(), t.gateway.public+"\t10.77.0.0/24"), "the gateway keeps its addresses")

	stop = t.watch()
	t.other.blocked.Store(true)
	waitFor(20*time.Second, "back to the gateway when the path breaks", t.relayed)
	gap = stop()
	log.Printf("longest gap after a break: %v", gap)
	expect(gap < 12*time.Second, "the gateway takes over soon")
	t.other.blocked.Store(false)
	waitFor(60*time.Second, "direct again", t.direct)

	t.behind()

	before := t.serviceID()
	run("taskkill", "/F", "/PID", before)
	waitFor(30*time.Second, "Windows starts a killed service again", func() bool {
		id := t.serviceID()
		return id != "0" && id != before
	})
	waitFor(60*time.Second, "direct after a killed service", t.direct)

	powershell("Restart-Service 'WireGuardTunnel$" + tunnel + "'")
	waitFor(90*time.Second, "direct after a restart of the tunnel", t.direct)

	t.stopAgent() // The device that leaves does not cooperate.
	t.gateway.group.Store(false)
	waitFor(10*time.Second, "a device that left the group is removed", t.onlyGateway)
	t.gateway.group.Store(true)
	t.startAgent()
	waitFor(60*time.Second, "direct after joining again", t.direct)

	t.gateway.silent.Store(true)
	waitFor(30*time.Second, "no direct paths without the gateway's answers", func() bool {
		return t.onlyGateway() && t.relayed()
	})
	t.gateway.silent.Store(false)
	waitFor(60*time.Second, "direct when it answers again", t.direct)

	t.disable()
	t.stopTunnel()

	// Last, because the WireGuard app then blocks all other traffic, and
	// GitHub loses contact with this machine for a moment.
	t.startTunnel("0.0.0.0/0")
	run(t.program, "enable", "--yes")
	waitFor(60*time.Second, "a direct path with a tunnel for all traffic", t.direct)
	t.disable()
	t.stopTunnel()
}

func (t *test) disable() {
	log.Print(run(t.program, "disable"))
	expect(t.onlyGateway() && exec.Command("sc.exe", "query", service).Run() != nil,
		"turning it off leaves nothing behind")
	waitFor(20*time.Second, "the gateway again", t.relayed)
}

// The other PC cheats: it sends packets for the address that this PC has in
// its home network, which the gateway would never let through.
func (t *test) behind() {
	arrives := func() bool {
		before := t.received.Load()
		t.other.set("peer", pcKey.public, "allowed-ips", pcIP+"/32,"+t.lan.String()+"/32")
		connection := must(t.other.net.Dial("udp", t.lan.String()+":10"))
		defer connection.Close()
		for range 5 {
			connection.Write([]byte("x"))
			time.Sleep(50 * time.Millisecond)
		}
		return t.received.Load() != before
	}
	expect(!arrives(), "the other PC cannot reach this PC's address at home")
	setting := "Set-NetIPInterface -InterfaceAlias " + tunnel + " -AddressFamily IPv4 -WeakHostReceive "
	powershell(setting + "Enabled")
	expect(arrives(), "the test would notice if it could")
	waitFor(60*time.Second, "back to the gateway when Windows would let such packets in", t.relayed)
	expect(!arrives(), "such packets no longer arrive")
	t.other.set("peer", pcKey.public, "allowed-ips", "")
	powershell(setting + "Disabled")
	waitFor(90*time.Second, "direct when it is safe again", t.direct)
}

func main() {
	if address := os.Getenv("VEIL_TEST_WG"); address != "" {
		os.Exit(actAsWg(address, os.Args[1:]))
	}
	if os.Getenv("GITHUB_ACTIONS") != "true" {
		fmt.Println("This changes network settings. It runs only on GitHub.")
		os.Exit(1)
	}
	log.SetFlags(log.Ltime)
	t := &test{
		program: must(filepath.Abs(os.Args[1])),
		example: must(filepath.Abs(os.Args[2])),
		folder:  must(os.MkdirTemp("", "veil")),
	}
	route := must(net.Dial("udp", "192.0.2.1:9"))
	t.lan = route.LocalAddr().(*net.UDPAddr).AddrPort().Addr()
	t.gateway, t.other = network(t.lan)
	// Everything for this program, because the firewall of Windows would
	// otherwise block what the other PC sends to this one.
	powershell("New-NetFirewallRule -DisplayName veil-test -Program '" + must(os.Executable()) + "' -Action Allow | Out-Null")
	go answer(must(net.ListenPacket("udp4", ":9")))
	go func() {
		connection := must(net.ListenPacket("udp4", ":10"))
		for {
			if _, _, err := connection.ReadFrom(make([]byte, 9)); err == nil {
				t.received.Add(1)
			}
		}
	}()
	defer func() {
		if problem := recover(); problem != nil {
			log.Print(problem)
			for _, file := range []string{
				filepath.Join(os.Getenv("ProgramFiles"), "Veil", "direct.log"),
				filepath.Join(t.folder, "other.log"),
			} {
				text, _ := os.ReadFile(file)
				log.Printf("--- %s\n%s", file, text)
			}
			for _, what := range []string{"allowed-ips", "transfer", "latest-handshakes", "endpoints"} {
				output, _ := exec.Command(wgProgram, "show", tunnel, what).CombinedOutput()
				log.Printf("--- pc %s\n%s--- other\n%s", what, output, t.other.show(what))
			}
			os.Exit(1)
		}
	}()
	t.all()
}
