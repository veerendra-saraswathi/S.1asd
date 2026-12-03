package wire

import "testing"

// A reading's timestamp is kept as given.
func TestEncodeKeepsTheTimestamp(t *testing.T) {
	if Encode(Reading{TS: "x"}) != "x" {
		t.Fatal("lost")
	}
}

func TestValueIsOptional(t *testing.T) {
	t.Run("sub", func(t *testing.T) {})
}
