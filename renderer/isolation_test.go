package main

import (
	"os"
	"os/exec"
	"syscall"
	"testing"
)

func TestNetworkDenied(t *testing.T) {
	if os.Getenv("PROBE") == "1" {
		if !isolate() {
			os.Exit(2)
		}
		for _, family := range []int{syscall.AF_INET, syscall.AF_INET6, syscall.AF_UNIX} {
			if _, err := syscall.Socket(family, syscall.SOCK_STREAM, 0); err != syscall.EPERM {
				os.Exit(3)
			}
		}
		if render("source", "output") != nil {
			os.Exit(4)
		}
		os.Exit(0)
	}
	dir := t.TempDir()
	root, out := fixture(t, site("ok"))
	if err := os.Rename(root, dir+"/source"); err != nil {
		t.Fatal(err)
	}
	if err := os.Rename(out, dir+"/output"); err != nil {
		t.Fatal(err)
	}
	cmd := exec.Command(os.Args[0], "-test.run=^TestNetworkDenied$")
	// Wie in apps/releases/templates.py. Weitere glibc-Arenen sprengen sonst gelegentlich RLIMIT_AS.
	cmd.Env = []string{"PROBE=1", "GOMAXPROCS=2", "MALLOC_ARENA_MAX=1"}
	cmd.Dir = dir
	if data, err := cmd.CombinedOutput(); err != nil {
		t.Fatalf("%v %s", err, data)
	}
}
