// app reads readings and sends them on, at most 20 a second.
//
// It never writes to the device.
package main

import (
	"flag"
	"os"

	"example.com/goapp/internal/wire"
)

func env(name, fallback string) string {
	if v := os.Getenv(name); v != "" {
		return v
	}
	return fallback
}

func main() {
	addr := flag.String("addr", env("APP_ADDR", ":9000"), "address to listen on")
	rate := flag.Float64("rate-hz", 1,
		"readings sent per second, "+"up to 20")
	var token string
	flag.StringVar(&token, "token-file", os.Getenv("APP_TOKEN_FILE"), "file holding the token")
	flag.Parse()
	_, _, _ = addr, rate, wire.Reading{}
}
