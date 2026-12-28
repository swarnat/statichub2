// StaticHub v1 compiles literal includes to native template calls before
// html/template analyzes the contexts of the complete page.
package main

import (
	"errors"
	"html/template"
	"os"
	"sort"
	"strings"
	"text/template/parse"
)

type object = map[string]any
type compiler struct {
	*budget
	active map[string]bool
	tpl    *template.Template
}

var badData = errors.New("invalid data")
var missing = errors.New("invalid source or include")
var execution = errors.New("execution failed")
var invalid = errors.New("invalid template")

func render(src, dst string) error {
	root, err := openDirectory(src)
	if err != nil {
		return err
	}
	defer root.Close()
	out, err := openDirectory(dst)
	if err != nil {
		return err
	}
	defer out.Close()
	b := &budget{root: root}
	spec, err := b.json("statichub.templates.json")
	pages, ok := spec["pages"].(object)
	if err != nil || len(spec) != 2 || spec["version"] != float64(1) || !ok || len(pages) == 0 || len(pages) > 128 {
		return badData
	}
	site, err := b.json("_data/site.json")
	if err != nil {
		return badData
	}
	names := make([]string, 0, len(pages))
	for name := range pages {
		names = append(names, name)
	}
	sort.Strings(names)
	for _, name := range names {
		page, ok := pages[name].(object)
		if !ok || !validPath(name) {
			return badData
		}
		c := compiler{b, map[string]bool{}, template.New("page").Option("missingkey=error")}
		if err := c.renderPage(out, name, page, site); err != nil {
			return err
		}
	}
	return nil
}

func (c *compiler) renderPage(out *os.Root, name string, page, site object) error {
	if err := c.compile("_pages/" + name); err != nil {
		return err
	}
	if err := parents(out, name, true); err != nil {
		return err
	}
	f, err := out.OpenFile(name, os.O_CREATE|os.O_WRONLY|os.O_EXCL, 0644)
	if err != nil {
		return err
	}
	writer := &limitedWriter{Writer: f, budget: c.budget}
	err = c.tpl.ExecuteTemplate(writer, "_pages/"+name, object{"Site": site, "Page": page})
	if closeErr := f.Close(); err != nil || closeErr != nil {
		return execution
	}
	return nil
}

func (c *compiler) compile(name string) error {
	if c.active[name] || len(c.active) > 8 {
		return missing
	}
	c.active[name] = true
	defer delete(c.active, name)
	data, err := c.read(name)
	if err != nil {
		return missing
	}
	// Even a definition named after the source must not replace the root.
	trees := make(map[string]*parse.Tree)
	tree, err := parse.New(name).Parse(string(data), "", "", trees, object{"include": true})
	if err != nil || len(trees) != 1 || trees[name] != tree {
		return invalid
	}
	if err := c.rewrite(tree.Root); err != nil {
		return err
	}
	_, err = c.tpl.AddParseTree(name, tree)
	return err
}

func (c *compiler) rewrite(list *parse.ListNode) error {
	if list == nil {
		return nil
	}
	for i, n := range list.Nodes {
		var branch *parse.BranchNode
		switch v := n.(type) {
		case *parse.TextNode:
			continue
		case *parse.IfNode:
			branch = &v.BranchNode
		case *parse.RangeNode:
			branch = &v.BranchNode
		case *parse.ActionNode:
			node, err := c.rewriteAction(v)
			if err != nil {
				return err
			}
			list.Nodes[i] = node
			continue
		default:
			return invalid
		}
		if !simple(branch.Pipe) {
			return invalid
		}
		if err := c.rewrite(branch.List); err != nil {
			return err
		}
		if err := c.rewrite(branch.ElseList); err != nil {
			return err
		}
	}
	return nil
}

func (c *compiler) rewriteAction(v *parse.ActionNode) (parse.Node, error) {
	args := v.Pipe.Cmds[0].Args
	if simple(v.Pipe) {
		return v, nil
	}
	if len(args) != 2 || len(v.Pipe.Cmds) != 1 || len(v.Pipe.Decl) != 0 || args[0].String() != "include" {
		return nil, invalid
	}
	file, ok := args[1].(*parse.StringNode)
	if !ok || !strings.HasPrefix(file.Text, "_includes/") || !validPath(file.Text) {
		return nil, invalid
	}
	if err := c.compile(file.Text); err != nil {
		return nil, err
	}
	// Use a parser-created $ pipeline so html/template can specialize the
	// include for each calling context without trusting rendered strings.
	call, _ := parse.Parse("call", `{{template "file" $}}`, "", "")
	node := call["call"].Root.Nodes[0].(*parse.TemplateNode)
	node.Name = file.Text
	return node, nil
}

func simple(p *parse.PipeNode) bool {
	if len(p.Cmds) != 1 || len(p.Cmds[0].Args) != 1 {
		return false
	}
	for _, v := range p.Decl {
		if v.Ident[0] == "$" {
			return false
		}
	}
	switch p.Cmds[0].Args[0].(type) {
	case *parse.FieldNode, *parse.VariableNode, *parse.DotNode, *parse.StringNode, *parse.BoolNode, *parse.NumberNode:
		return true
	}
	return false
}
