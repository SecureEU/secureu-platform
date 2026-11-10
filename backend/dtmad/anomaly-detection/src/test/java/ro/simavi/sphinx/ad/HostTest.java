package ro.simavi.sphinx.ad;

import inet.ipaddr.IPAddress;
import inet.ipaddr.IPAddressString;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertNull;

/**
 * ReputationServiceImpl parses the C&C blacklist with this library (IPAddressString/IPAddress),
 * so a compressed IPv6 address and its expanded form have to normalise to the same text or the
 * same host is matched twice - or not at all.
 *
 * <p>This used to resolve a public hostname through DNS and assert nothing, so it passed only on a
 * machine with working name resolution and proved nothing on one. The DNS lookup is gone; what is
 * left is the address handling AD actually depends on.
 */
class HostTest {

    @Test
    @DisplayName("a compressed IPv6 address expands to its full form")
    void compressedIPv6ExpandsToTheFullForm() {
        IPAddress addr = new IPAddressString("2001:db8:0:1234:0:567:8:1").getAddress();

        assertNotNull(addr, "a well-formed IPv6 literal has to parse");
        assertEquals("2001:0db8:0000:1234:0000:0567:0008:0001", addr.toFullString());
    }

    @Test
    @DisplayName("the expanded and compressed spellings are the same address")
    void expandedAndCompressedSpellingsMatch() {
        IPAddress compressed = new IPAddressString("2001:db8::1").getAddress();
        IPAddress expanded =
                new IPAddressString("2001:0db8:0000:0000:0000:0000:0000:0001").getAddress();

        assertEquals(expanded, compressed);
        assertEquals(expanded.toFullString(), compressed.toFullString());
    }

    @Test
    @DisplayName("a malformed address is null rather than an exception")
    void aMalformedAddressIsNull() {
        // Callers test for null; getAddress() must not throw on junk from a flow record.
        assertNull(new IPAddressString("not-an-address").getAddress());
    }
}
