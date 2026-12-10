package epub

import (
	"archive/zip"
	"bytes"
	"encoding/xml"
	"fmt"
	stdhtml "html"
	"io"
	"path"
	"regexp"
	"strings"
)

var (
	kepubSkipTags = map[string]bool{
		"script": true, "style": true, "pre": true, "code": true, "kbd": true,
		"samp": true, "svg": true, "math": true, "title": true, "head": true,
	}
	kepubBlockTags = map[string]bool{
		"p": true, "li": true, "h1": true, "h2": true, "h3": true, "h4": true,
		"h5": true, "h6": true, "blockquote": true, "figcaption": true,
		"td": true, "th": true, "dt": true, "dd": true,
	}
	sentenceChunkRE = regexp.MustCompile(`(?s).+?(?:[.!?。！？]["'”’»)\]]*\s+|$)`)
)

type xmlNode struct {
	isText   bool
	text     string
	name     xml.Name
	attrs    []xml.Attr
	children []*xmlNode
}

func parseXMLTree(raw []byte) (*xmlNode, error) {
	dec := xml.NewDecoder(bytes.NewReader(raw))
	var stack []*xmlNode
	var root *xmlNode
	for {
		tok, err := dec.Token()
		if err == io.EOF {
			break
		}
		if err != nil {
			return nil, err
		}
		switch t := tok.(type) {
		case xml.StartElement:
			node := &xmlNode{name: t.Name, attrs: append([]xml.Attr(nil), t.Attr...)}
			if len(stack) == 0 {
				root = node
			} else {
				p := stack[len(stack)-1]
				p.children = append(p.children, node)
			}
			stack = append(stack, node)
		case xml.EndElement:
			if len(stack) > 0 {
				stack = stack[:len(stack)-1]
			}
		case xml.CharData:
			if len(stack) > 0 {
				p := stack[len(stack)-1]
				p.children = append(p.children, &xmlNode{isText: true, text: string(t)})
			}
		}
	}
	return root, nil
}

func serializeXMLTree(buf *bytes.Buffer, n *xmlNode, isRoot bool) {
	if n.isText {
		writeXMLText(buf, n.text)
		return
	}
	tag := n.name.Local
	buf.WriteByte('<')
	buf.WriteString(tag)
	hasXMLNS := false
	for _, a := range n.attrs {
		if a.Name.Space == "" && a.Name.Local == "xmlns" {
			hasXMLNS = true
		}
		k := a.Name.Local
		if a.Name.Space == "http://www.w3.org/XML/1998/namespace" {
			k = "xml:" + k
		} else if a.Name.Space == "http://www.idpf.org/2007/ops" {
			k = "epub:" + k
		} else if a.Name.Space == "http://www.w3.org/1999/xlink" {
			k = "xlink:" + k
		} else if a.Name.Space == "xmlns" {
			k = "xmlns:" + k
		}
		buf.WriteByte(' ')
		buf.WriteString(k)
		buf.WriteString(`="`)
		buf.WriteString(stdhtml.EscapeString(a.Value))
		buf.WriteByte('"')
	}
	if isRoot && !hasXMLNS && n.name.Space != "" {
		buf.WriteString(` xmlns="`)
		buf.WriteString(n.name.Space)
		buf.WriteByte('"')
	}
	if len(n.children) == 0 && (tag == "meta" || tag == "link" || tag == "br" || tag == "hr" || tag == "img") {
		buf.WriteString("/>")
		return
	}
	buf.WriteByte('>')
	for _, c := range n.children {
		serializeXMLTree(buf, c, false)
	}
	buf.WriteString("</")
	buf.WriteString(tag)
	buf.WriteByte('>')
}

func writeXMLText(buf *bytes.Buffer, s string) {
	for _, r := range s {
		switch r {
		case '&':
			buf.WriteString("&amp;")
		case '<':
			buf.WriteString("&lt;")
		case '>':
			buf.WriteString("&gt;")
		default:
			buf.WriteRune(r)
		}
	}
}

func splitSentenceSegments(s string) []string {
	if strings.TrimSpace(s) == "" {
		return nil
	}
	parts := sentenceChunkRE.FindAllString(s, -1)
	if len(parts) == 0 {
		return []string{s}
	}
	var merged []string
	for _, p := range parts {
		if p == "" {
			continue
		}
		if strings.TrimSpace(p) == "" && len(merged) > 0 {
			merged[len(merged)-1] += p
		} else {
			merged = append(merged, p)
		}
	}
	return merged
}

func findChildLocal(n *xmlNode, local string) *xmlNode {
	for _, c := range n.children {
		if !c.isText && c.name.Local == local {
			return c
		}
	}
	return nil
}

func containsLocalOrID(n *xmlNode, local, id string) bool {
	if !n.isText {
		if local != "" && n.name.Local == local {
			return true
		}
		if id != "" {
			for _, a := range n.attrs {
				if a.Name.Local == "id" && a.Value == id {
					return true
				}
			}
		}
	}
	for _, c := range n.children {
		if containsLocalOrID(c, local, id) {
			return true
		}
	}
	return false
}

// TransformXHTMLToKePub injects Kobo div#book-columns > div#book-inner and sentence-level span.koboSpan wrappers.
func TransformXHTMLToKePub(raw []byte) []byte {
	root, err := parseXMLTree(raw)
	if err != nil || root == nil {
		return raw
	}
	body := findChildLocal(root, "body")
	if body == nil {
		return raw
	}
	if containsLocalOrID(body, "svg", "") || containsLocalOrID(body, "", "book-columns") {
		return raw
	}

	bookInner := &xmlNode{
		name:     xml.Name{Local: "div"},
		attrs:    []xml.Attr{{Name: xml.Name{Local: "id"}, Value: "book-inner"}},
		children: body.children,
	}
	bookColumns := &xmlNode{
		name:     xml.Name{Local: "div"},
		attrs:    []xml.Attr{{Name: xml.Name{Local: "id"}, Value: "book-columns"}},
		children: []*xmlNode{bookInner},
	}
	body.children = []*xmlNode{bookColumns}

	paraCounter := 0
	segCounter := 0
	nextID := func() string {
		if paraCounter == 0 {
			paraCounter = 1
		}
		segCounter++
		return fmt.Sprintf("kobo.%d.%d", paraCounter, segCounter)
	}
	makeSpan := func(id string, children ...*xmlNode) *xmlNode {
		return &xmlNode{
			name: xml.Name{Local: "span"},
			attrs: []xml.Attr{
				{Name: xml.Name{Local: "class"}, Value: "koboSpan"},
				{Name: xml.Name{Local: "id"}, Value: id},
			},
			children: children,
		}
	}

	var walk func(*xmlNode)
	walk = func(el *xmlNode) {
		if el.isText {
			return
		}
		if kepubSkipTags[el.name.Local] {
			return
		}
		if el.name.Local == "span" {
			for _, a := range el.attrs {
				if a.Name.Local == "class" && strings.Contains(" "+a.Value+" ", " koboSpan ") {
					return
				}
			}
		}
		if kepubBlockTags[el.name.Local] {
			paraCounter++
			segCounter = 0
		}
		newChildren := make([]*xmlNode, 0, len(el.children))
		for _, c := range el.children {
			if c.isText {
				if strings.TrimSpace(c.text) == "" {
					newChildren = append(newChildren, c)
					continue
				}
				for _, seg := range splitSentenceSegments(c.text) {
					newChildren = append(newChildren, makeSpan(nextID(), &xmlNode{isText: true, text: seg}))
				}
				continue
			}
			if c.name.Local == "img" {
				newChildren = append(newChildren, makeSpan(nextID(), c))
				continue
			}
			walk(c)
			newChildren = append(newChildren, c)
		}
		el.children = newChildren
	}
	walk(bookInner)

	var out bytes.Buffer
	out.WriteString(`<?xml version="1.0" encoding="UTF-8"?>` + "\n")
	serializeXMLTree(&out, root, true)
	return out.Bytes()
}

func reflowableSpinePaths(zr *zip.Reader) map[string]bool {
	readEntry := func(name string) ([]byte, bool) {
		for _, f := range zr.File {
			if f.Name == name {
				rc, err := f.Open()
				if err != nil {
					return nil, false
				}
				b, err := io.ReadAll(rc)
				rc.Close()
				return b, err == nil
			}
		}
		return nil, false
	}
	containerRaw, ok := readEntry("META-INF/container.xml")
	if !ok {
		return nil
	}
	opfPath := ""
	dec := xml.NewDecoder(bytes.NewReader(containerRaw))
	for {
		tok, err := dec.Token()
		if err != nil {
			break
		}
		if se, ok := tok.(xml.StartElement); ok && se.Name.Local == "rootfile" {
			opfPath = xmlAttr(se, "full-path")
			break
		}
	}
	if opfPath == "" {
		return nil
	}
	opfRaw, ok := readEntry(opfPath)
	if !ok {
		return nil
	}
	type mItem struct {
		resolved  string
		mediaType string
		props     string
	}
	manifest := map[string]mItem{}
	var spineIDs []string
	opfDir := path.Dir(opfPath)
	dec = xml.NewDecoder(bytes.NewReader(opfRaw))
	for {
		tok, err := dec.Token()
		if err != nil {
			break
		}
		se, ok := tok.(xml.StartElement)
		if !ok {
			continue
		}
		switch se.Name.Local {
		case "item":
			id := xmlAttr(se, "id")
			href := xmlAttr(se, "href")
			if id != "" && href != "" {
				manifest[id] = mItem{
					resolved:  path.Clean(path.Join(opfDir, href)),
					mediaType: xmlAttr(se, "media-type"),
					props:     " " + xmlAttr(se, "properties") + " ",
				}
			}
		case "itemref":
			if idref := xmlAttr(se, "idref"); idref != "" {
				spineIDs = append(spineIDs, idref)
			}
		}
	}
	targets := map[string]bool{}
	for _, id := range spineIDs {
		it, ok := manifest[id]
		if !ok || it.mediaType != "application/xhtml+xml" {
			continue
		}
		if strings.Contains(it.props, " nav ") || strings.Contains(it.props, " svg ") {
			continue
		}
		targets[it.resolved] = true
	}
	return targets
}

// EPUBToKePubBytes converts an EPUB 3 archive in memory into a Kobo KePub archive.
func EPUBToKePubBytes(epubBytes []byte) ([]byte, error) {
	zr, err := zip.NewReader(bytes.NewReader(epubBytes), int64(len(epubBytes)))
	if err != nil {
		return nil, err
	}
	targets := reflowableSpinePaths(zr)
	var out bytes.Buffer
	zw := zip.NewWriter(&out)

	var ordered []*zip.File
	for _, f := range zr.File {
		if f.Name == "mimetype" {
			ordered = append(ordered, f)
		}
	}
	for _, f := range zr.File {
		if f.Name != "mimetype" {
			ordered = append(ordered, f)
		}
	}
	for _, f := range ordered {
		rc, err := f.Open()
		if err != nil {
			return nil, err
		}
		data, err := io.ReadAll(rc)
		rc.Close()
		if err != nil {
			return nil, err
		}
		if targets[f.Name] {
			data = TransformXHTMLToKePub(data)
		}
		method := zip.Deflate
		if f.Name == "mimetype" {
			method = zip.Store
		}
		if err := writeZipEntry(zw, f.Name, data, f.Modified, method); err != nil {
			return nil, err
		}
	}
	if err := zw.Close(); err != nil {
		return nil, err
	}
	return out.Bytes(), nil
}
