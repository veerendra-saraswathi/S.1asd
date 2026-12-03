// Package wire is the reading as it is sent: JSON, in the shape of msg.schema.json.
package wire

// Reading is one message.
type Reading struct {
	TS    string   `json:"ts"`
	Value *float64 `json:"value,omitempty"`
	Unit  string   `json:"unit,omitempty"`
}

// Bad is a reading that does not hold to the schema.
type Bad struct {
	TS    string `json:"ts,omitempty"`
	Extra int    `json:"extra"`
}

// Encode formats r.
func Encode(r Reading) string { return r.TS }
