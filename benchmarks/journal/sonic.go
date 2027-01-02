//go:build sonic

package main

import (
	"unicode/utf8"

	"github.com/bytedance/sonic"
)

// Build with -tags sonic -ldflags "-X main.codec=decode" (or encode, both).
var codec string

func init() {
	require(codec == "decode" || codec == "encode" || codec == "both")
	require(sonic.APIKind == sonic.UseSonicJSON)
	api := sonic.Config{CopyString: true, ValidateString: true, CaseSensitive: true}.Froze()
	if codec == "decode" || codec == "both" {
		// Sonic can replace invalid UTF-8. Reject it as the other readers do.
		decodeFrame = func(body []byte, v any) error {
			require(utf8.Valid(body))
			return api.Unmarshal(body, v)
		}
	}
	if codec == "encode" || codec == "both" {
		encodeBatch = func(v any) []byte { data, err := api.Marshal(v); must(err); return data }
	}
}
