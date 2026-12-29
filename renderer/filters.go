package main

import (
	"cmp"
	"html/template"
	"strings"
	"text/template/parse"
)

func loadData(b *budget, spec object) (object, error) {
	if spec["version"] == float64(1) && len(spec) == 2 {
		return nil, nil
	}
	sources, ok := spec["sources"].(object)
	if !ok || spec["version"] != float64(2) || len(spec) != 3 || len(sources) == 0 {
		return nil, badData
	}
	data, err := b.json("_data/statichub-values.json")
	if err != nil || len(data) != len(sources) {
		return nil, badData
	}
	for name := range sources {
		if _, ok := data[name].([]any); !ok {
			return nil, badData
		}
	}
	return data, nil
}

func number(v any) (float64, bool) {
	if i, ok := v.(int); ok {
		return float64(i), true
	}
	n, ok := v.(float64)
	return n, ok
}

// JSON numbers arrive as float64, integral template literals as int.
func equal(a, b any) (bool, error) {
	switch v := a.(type) {
	case string:
		if w, ok := b.(string); ok {
			return v == w, nil
		}
	case bool:
		if w, ok := b.(bool); ok {
			return v == w, nil
		}
	default:
		x, xok := number(a)
		y, yok := number(b)
		if xok && yok {
			return cmp.Compare(x, y) == 0, nil
		}
	}
	return false, badData
}

func numeric(test func(float64, float64) bool) func(any, any) (bool, error) {
	return func(a, b any) (bool, error) {
		x, xok := number(a)
		y, yok := number(b)
		if !xok || !yok {
			return false, badData
		}
		return test(x, y), nil
	}
}

func every(first, second bool, rest ...bool) bool {
	for _, v := range rest {
		if !v {
			return false
		}
	}
	return first && second
}

func anyOf(first, second bool, rest ...bool) bool {
	for _, v := range rest {
		if v {
			return true
		}
	}
	return first || second
}

var filters = template.FuncMap{
	"contains":           strings.Contains,
	"containsIgnoreCase": func(s, sub string) bool { return strings.Contains(strings.ToLower(s), strings.ToLower(sub)) },
	"eq":                 equal,
	"ne":                 func(a, b any) (bool, error) { same, err := equal(a, b); return !same, err },
	"lt":                 numeric(func(a, b float64) bool { return a < b }),
	"le":                 numeric(func(a, b float64) bool { return a <= b }),
	"gt":                 numeric(func(a, b float64) bool { return a > b }),
	"ge":                 numeric(func(a, b float64) bool { return a >= b }),
	"and":                every,
	"or":                 anyOf,
	"not":                func(b bool) bool { return !b },
	"len":                func(values []any) int { return len(values) },
}

func (c *compiler) allowed(p *parse.PipeNode) bool {
	if simple(p) {
		return true
	}
	if c.data == nil || len(p.Cmds) != 1 || len(p.Decl) != 0 {
		return false
	}
	args := p.Cmds[0].Args
	id, ok := args[0].(*parse.IdentifierNode)
	if !ok || filters[id.Ident] == nil {
		return false
	}
	for _, arg := range args[1:] {
		switch a := arg.(type) {
		case *parse.PipeNode:
			if !c.allowed(a) {
				return false
			}
		case *parse.FieldNode, *parse.VariableNode, *parse.DotNode, *parse.StringNode, *parse.BoolNode, *parse.NumberNode:
		default:
			return false
		}
	}
	return true
}
