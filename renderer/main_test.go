package main

import (
	"os"
	"path/filepath"
	"strings"
	"testing"
)

func fixture(t *testing.T, files map[string]string) (string, string) {
	t.Helper()
	root, out := t.TempDir(), t.TempDir()
	for name, s := range files {
		p := filepath.Join(root, name)
		if err := os.MkdirAll(filepath.Dir(p), 0755); err != nil {
			t.Fatal(err)
		}
		if err := os.WriteFile(p, []byte(s), 0644); err != nil {
			t.Fatal(err)
		}
	}
	return root, out
}

func site(page string) map[string]string {
	return map[string]string{
		"statichub.templates.json": `{"version":1,"pages":{"index.html":{"title":"Hi"}}}`,
		"_pages/index.html":        page,
		"_data/site.json":          `{"x":"javascript:alert(1)\"</script>","list":["a","b"]}`,
	}
}

func TestContexts(t *testing.T) {
	const inc = `{{include "_includes/a.html"}}`
	files := site(`{{$v := .Page.title}}{{if $v}}{{$v}}{{end}}{{range .Site.list}}{{.}}{{end}}` + inc + `<b title="` + inc + `"><a href="` + inc + `"><script>let x=` + inc + `</script>`)
	files["_includes/a.html"] = `{{include "_includes/b.html"}}`
	files["_includes/b.html"] = `{{.Site.x}}`
	root, out := fixture(t, files)
	if err := render(root, out); err != nil {
		t.Fatal(err)
	}
	b, err := os.ReadFile(filepath.Join(out, "index.html"))
	if err != nil {
		t.Fatal(err)
	}
	for _, part := range []string{
		`Hiabjavascript:alert(1)&#34;&lt;/script&gt;`,
		`title="javascript:alert(1)&#34;&lt;/script&gt;"`,
		`href="#ZgotmplZ"`,
		`\u003c/script\u003e`,
	} {
		if !strings.Contains(string(b), part) {
			t.Errorf("missing %s in %s", part, b)
		}
	}
}

func TestRejected(t *testing.T) {
	for _, s := range []string{
		`{{.Page.missing}}`,
		`{{env "HOME"}}`,
		`{{http "x"}}`,
		`{{safeHTML .Site.x}}`,
		`{{printf "%s" .}}`,
		`{{include .Page.title}}`,
		`{{include "/etc/passwd"}}`,
		`{{include "_includes/../_pages/other.html"}}`,
		`{{include "_includes/a\\b.html"}}`,
		`{{include "_includes/missing.html"}}`,
		`{{if .Site}}`,
		`{{include "_includes/a.html" | include "x"}}`,
		`{{template "page"}}`,
	} {
		files := site(s)
		files["_pages/other.html"] = "private"
		files["_includes/a.html"] = "hi"
		root, out := fixture(t, files)
		if render(root, out) == nil {
			t.Errorf("accepted %s", s)
		}
	}
	for _, bad := range []string{
		`{}`,
		`{"version":2,"pages":{"index.html":{}}}`,
		`{"version":1,"pages":{"index.html":null}}`,
		`{"version":1,"pages":{"index.html":{}},"other":true}`,
		`{"version":1,"version":1,"pages":{"index.html":{}}}`,
	} {
		f := site("ok")
		f["statichub.templates.json"] = bad
		root, out := fixture(t, f)
		if render(root, out) == nil {
			t.Errorf("accepted %s", bad)
		}
	}
}

func TestLinks(t *testing.T) {
	for _, target := range []string{"../_data", "../../another-domain", t.TempDir(), "_data"} {
		root, out := fixture(t, site(`{{include "_includes/x.html"}}`))
		if err := os.WriteFile(filepath.Join(root, "_data/x.html"), []byte("private"), 0644); err != nil {
			t.Fatal(err)
		}
		if err := os.Symlink(target, filepath.Join(root, "_includes")); err != nil {
			t.Fatal(err)
		}
		if render(root, out) == nil {
			t.Error("followed symlink")
		}
	}
}

func TestLimits(t *testing.T) {
	f := site(`{{range .Site.list}}{{range $.Site.list}}{{range $.Site.list}}` + strings.Repeat("x", 700000) + `{{end}}{{end}}{{end}}`)
	root, out := fixture(t, f)
	if render(root, out) == nil {
		t.Fatal("unbounded output")
	}
}

func TestCycleDepthAndData(t *testing.T) {
	for _, mode := range []string{"cycle", "depth", "json", "size", "missing"} {
		f := site(`{{include "_includes/a.html"}}`)
		f["_includes/a.html"] = "ok"
		switch mode {
		case "cycle":
			f["_includes/a.html"] = f["_pages/index.html"]
		case "depth":
			for i := rune('a'); i < 'j'; i++ {
				f["_includes/"+string(i)+".html"] = `{{include "_includes/` + string(i+1) + `.html"}}`
			}
			f["_includes/j.html"] = "ok"
		case "json":
			f["_data/site.json"] = "[]"
		case "size":
			f["_includes/a.html"] = strings.Repeat("x", 1<<20+1)
		case "missing":
			f["_includes/a.html"] = "{{.Site.absent}}"
		}
		root, out := fixture(t, f)
		if render(root, out) == nil {
			t.Errorf("accepted %s", mode)
		}
	}
}

func TestMissingInAttribute(t *testing.T) {
	f := site(`<a href="{{include "_includes/a.html"}}">`)
	f["_includes/a.html"] = "{{.Site.missing}}"
	root, out := fixture(t, f)
	if render(root, out) == nil {
		t.Error("missing key in contextual include")
	}
}

func TestOutputSymlink(t *testing.T) {
	f := site("ok")
	f["statichub.templates.json"] = `{"version":1,"pages":{"sub/index.html":{}}}`
	f["_pages/sub/index.html"] = "ok"
	root, out := fixture(t, f)
	if err := os.Mkdir(filepath.Join(out, "other"), 0755); err != nil {
		t.Fatal(err)
	}
	if err := os.Symlink("other", filepath.Join(out, "sub")); err != nil {
		t.Fatal(err)
	}
	if render(root, out) == nil {
		t.Error("accepted output alias")
	}
}

func TestNoRebinding(t *testing.T) {
	for _, s := range []string{
		`{{define "_pages/index.html"}}hello{{end}}`,
		`{{$ := .Site}}{{.}}`,
		`{{with .Site}}ok{{end}}`,
		`{{if .Site}}{{else}}{{env "X"}}{{end}}`,
	} {
		root, out := fixture(t, site(s))
		if render(root, out) == nil {
			t.Errorf("accepted %s", s)
		}
	}
}

func TestReadBudgets(t *testing.T) {
	for _, tc := range []struct{ count, size int }{{510, 1}, {9, 1 << 20}} {
		f := site(strings.Repeat(`{{include "_includes/a.html"}}`, tc.count))
		f["_includes/a.html"] = strings.Repeat("x", tc.size)
		root, out := fixture(t, f)
		if err := render(root, out); err != missing {
			t.Errorf("count %d: %v", tc.count, err)
		}
	}
}

func TestMetadataDirectory(t *testing.T) {
	files := site("{{.Page.title}}")
	files[".statichub/templates.json"] = files["statichub.templates.json"]
	delete(files, "statichub.templates.json")
	root, out := fixture(t, files)
	if err := render(root, out); err != nil {
		t.Fatal(err)
	}
	if data, err := os.ReadFile(filepath.Join(out, "index.html")); err != nil || string(data) != "Hi" {
		t.Fatalf("unexpected page: %q, %v", data, err)
	}
}
