// Command vocabloom is the composition root: wiring only, no business logic
// (plan §3). The Wails application and adapter construction land in M-G2/M-G3;
// until then this binary exists so `go build ./...` and CI exercise the tree.
package main

import "fmt"

// Version is the v0.2.0 rewrite line; kept here as the single source of truth
// for title bars, manifests and installers (parity with Python __version__).
const Version = "0.2.0-dev"

func main() {
	fmt.Printf("vocabloom %s (go rewrite, parity build in progress)\n", Version)
}
