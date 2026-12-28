package main

import (
	"bytes"
	"encoding/json"
	"errors"
	"io"
	"io/fs"
	"os"
	"strings"
	"unicode/utf8"
)

type budget struct {
	root                 *os.Root
	reads, input, output int
}

func validPath(name string) bool {
	return fs.ValidPath(name) && !strings.ContainsAny(name, "\\:\x00") && strings.HasSuffix(name, ".html") && len(name) <= 1000 && strings.Count(name, "/") < 31
}

// The staging tree is private and immutable during rendering. Root also
// confines opens if a component is replaced between Lstat and Open.
func (b *budget) read(name string) ([]byte, error) {
	b.reads++
	if b.reads > 512 {
		return nil, invalid
	}
	if err := parents(b.root, name, false); err != nil {
		return nil, err
	}
	info, err := b.root.Lstat(name)
	if err != nil || !info.Mode().IsRegular() {
		return nil, invalid
	}
	f, err := b.root.Open(name)
	if err != nil {
		return nil, invalid
	}
	defer f.Close()
	data, err := io.ReadAll(io.LimitReader(f, 1<<20+1))
	b.input += len(data)
	if err != nil || len(data) > 1<<20 || b.input > 8<<20 || !utf8.Valid(data) {
		return nil, invalid
	}
	return data, nil
}

type limitedWriter struct {
	io.Writer
	page   int
	budget *budget
}

func (w *limitedWriter) Write(p []byte) (int, error) {
	w.page += len(p)
	w.budget.output += len(p)
	if w.page > 4<<20 || w.budget.output > 32<<20 {
		return 0, invalid
	}
	return w.Writer.Write(p)
}

// Token walk rejects duplicate names (including escaped equivalents).
func unique(d *json.Decoder, depth int) bool {
	tok, err := d.Token()
	if err != nil || depth > 64 {
		return false
	}
	if tok != json.Delim('{') && tok != json.Delim('[') {
		return true
	}
	keys := map[string]bool{}
	for d.More() {
		if tok == json.Delim('{') {
			key, err := d.Token()
			s, ok := key.(string)
			if err != nil || !ok || keys[s] {
				return false
			}
			keys[s] = true
		}
		if !unique(d, depth+1) {
			return false
		}
	}
	_, err = d.Token()
	return err == nil
}

func (b *budget) json(name string) (object, error) {
	data, err := b.read(name)
	var obj object
	if err != nil || !unique(json.NewDecoder(bytes.NewReader(data)), 0) || json.Unmarshal(data, &obj) != nil || obj == nil {
		return nil, invalid
	}
	return obj, nil
}

func openDirectory(name string) (*os.Root, error) {
	info, err := os.Lstat(name)
	if err != nil || !info.IsDir() {
		return nil, invalid
	}
	return os.OpenRoot(name)
}

// MkdirAll follows symlinks inside the root. Reject aliases there too.
func parents(root *os.Root, name string, create bool) error {
	for i, ch := range name {
		if ch != '/' {
			continue
		}
		dir := name[:i]
		info, err := root.Lstat(dir)
		if create && errors.Is(err, fs.ErrNotExist) {
			if err := root.Mkdir(dir, 0755); err != nil {
				return err
			}
			continue
		}
		if err != nil || !info.IsDir() {
			return invalid
		}
	}
	return nil
}
