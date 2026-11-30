package middlewares

import (
	"net/http"

	"github.com/gin-gonic/gin"
)

// MaxBodyBytes is the largest request body any API route accepts.
//
// Every handler reads the whole body into memory via c.BindJSON before it
// looks at a single field, so without a ceiling a single POST decides how much
// the manager allocates. The largest legitimate payload on this surface is a
// user or organisation record measured in hundreds of bytes; 1 MiB is generous
// and still bounded.
const MaxBodyBytes int64 = 1 << 20

// LimitBody caps the request body and answers 413 when a client exceeds it.
//
// http.MaxBytesReader makes the read fail once the limit is passed, which the
// JSON decoder surfaces as a bind error - that alone would turn an oversized
// body into a misleading 400 "invalid payload", so the length is checked up
// front when the client declares one.
func (m *Middleware) LimitBody(c *gin.Context) {
	if c.Request.ContentLength > MaxBodyBytes {
		c.JSON(http.StatusRequestEntityTooLarge, gin.H{"error": "request body too large"})
		c.Abort()
		return
	}

	if c.Request.Body != nil {
		c.Request.Body = http.MaxBytesReader(c.Writer, c.Request.Body, MaxBodyBytes)
	}

	c.Next()
}
