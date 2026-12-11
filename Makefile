VERSION ?= dev
LDFLAGS ?= -s -w -X main.version=$(VERSION)

.PHONY: build test ui check clean

ui:
	cd setup-ui && npm run typecheck && npm run build

build:
	CGO_ENABLED=0 go build -trimpath -ldflags="$(LDFLAGS)" -o agu ./cmd/agu

test:
	CGO_ENABLED=0 go test -count=1 ./...

check: test
	CGO_ENABLED=0 go vet ./...
	CGO_ENABLED=0 go build -trimpath -ldflags="$(LDFLAGS)" ./cmd/agu

clean:
	rm -f agu agu.exe agu-*
