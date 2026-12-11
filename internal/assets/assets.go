// Package assets embeds static assets directly into the agu binary:
// NASA SRTM Prishtina contours, bundled Inter static TTF fonts for e-ink covers,
// and the compiled shadcn/ui local setup studio.
package assets

import "embed"

//go:embed prishtina_contours.json
var PrishtinaContoursJSON []byte

//go:embed setup/*
var SetupFS embed.FS

//go:embed fonts/*.ttf
var FontsFS embed.FS
