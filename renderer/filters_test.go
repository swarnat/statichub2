package main

import (
	"os"
	"path/filepath"
	"testing"
)

func dataSite(page string) map[string]string {
	files := site(page)
	files["statichub.templates.json"] = `{"version":2,"pages":{"index.html":{}},"sources":{"events":"events.json"}}`
	files["_data/statichub-values.json"] = `{"events":[{"title":"<Ähre>","hour":18.5,"yes":true}]}`
	return files
}

func TestFilters(t *testing.T) {
	for _, condition := range []string{
		".yes", "eq .yes true", "ne .yes false", "eq .title \"<Ähre>\"", "ne .title \"a\"",
		"eq .hour 18.5", "ne .hour 18", "gt .hour 18", "lt .hour 19", "le .hour 18.5", "ge .hour 18.5",
		"and .yes (contains .title \"Äh\") (containsIgnoreCase .title \"äh\")",
		"or false false (not false)", "not (contains .title \"äh\")", "eq (len $.Data.events) 1",
	} {
		root, out := fixture(t, dataSite("{{range .Data.events}}{{if "+condition+"}}{{.title}}{{end}}{{end}}"))
		if err := render(root, out); err != nil {
			t.Fatalf("%s %v", condition, err)
		}
		data, err := os.ReadFile(filepath.Join(out, "index.html"))
		if err != nil || string(data) != "&lt;Ähre&gt;" {
			t.Fatal(condition, string(data), err)
		}
	}
}
func TestFilterErrors(t *testing.T) {
	for _, condition := range []string{"ge .title 1", "eq .yes 1", "eq .hour \"18\"", "contains .hour \"8\"", "eq .missing true", "printf .title", "eq (call .title) true", "eq .hour 1 | not", "eq .title .yes", "eq .yes .title"} {
		root, out := fixture(t, dataSite("{{range .Data.events}}{{if "+condition+"}}bad{{end}}{{end}}"))
		if render(root, out) == nil {
			t.Fatal(condition)
		}
	}
	root, out := fixture(t, site("{{eq 1 1}}"))
	if render(root, out) == nil {
		t.Fatal("v1")
	}
}
