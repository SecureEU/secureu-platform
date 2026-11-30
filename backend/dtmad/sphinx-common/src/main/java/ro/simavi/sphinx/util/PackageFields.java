package ro.simavi.sphinx.util;

/**
 * Layout of one dtm-package record: the tshark "-T fields" columns of {@link #TSHARK_FIELDS}
 * followed by the {@link #TRAILER_FIELDS} every producer appends - TsharkProcessImpl,
 * TsharkOneProcessImpl, ToolProcessManager (pcap replay) and monitoring/tshark/capture.sh.
 *
 * The constants below are offsets into that one layout, so a producer that emits fewer columns
 * than {@link #FIELD_COUNT} makes consumers read past the end of the split array. Producer and
 * consumer therefore have to agree on FIELD_COUNT, and the static block fails loudly at class load
 * if the index constants and the name arrays are ever edited out of step.
 */
public class PackageFields {

    public static final int FRAME_NUMBER = 0;
    public static final int FRAME_TIME_DELTA = 1;
    public static final int FRAME_TIME = 2;

    public static final int FRAME_INTERFACE_NAME = 3;
    public static final int FRAME_INTERFACE_ID = 4;
    public static final int FRAME_INTERFACE_DESCRIPTION = 5;

    public static final int FRAME_CAP_LEN = 6;
    public static final int FRAME_LEN = 7;
    public static final int FRAME_PROTOCOLS = 8;
    public static final int ETH_SRC = 9;
    public static final int ETH_DST = 10;

    public static final int IP_SRC = 11;
    public static final int IP_DST = 12;
    public static final int IP = 13;
    public static final int IP_PROTO = 14;
    public static final int IP_SRC_HOST = 15;
    public static final int IP_DST_HOST = 16;

    public static final int TCP_PORT = 17;
    public static final int UDP_PORT = 18;
    public static final int IPV6 = 19;
    public static final int IPV6_ADDR = 20;
    public static final int IPV6_SRC = 21;
    public static final int IPV6_DST = 22;

    public static final int HTTP_HOST = 23;
    public static final int DNS_QRY_NAME = 24;

    public static final int TCP_STREAM = 25;
    public static final int TCP_SRC_PORT = 26;
    public static final int TCP_DST_PORT = 27;
    public static final int UDP_SCR_PORT= 28;
    public static final int UDP_DST_PORT = 29;

    public static final int WS_COL_INFO = 30;

    public static final int USERNAME = 31;

    public static final int HOSTNAME = 32;

    public static final int FILTER_CODE = 33;

    public static final int FROM_PCAP=34;

    public static final int PCAP_FILE=35;

    /**
     * The tshark columns, in emission order. Mirrored by dtm.tool.tshark.fields in
     * application.properties and by the -e list in monitoring/tshark/capture.sh.
     */
    public final static String[] TSHARK_FIELDS = new String[]{
            "frame.number", //0
            "frame.time_delta", //1
            "frame.time", //2
            "frame.interface_name", //3
            "frame.interface_id", //4
            "frame.interface_description", //5
            "frame.cap_len", //6
            "frame.len", //7
            "frame.protocols", //8
            "eth.src", //9
            "eth.dst", //10
            "ip.src", //11
            "ip.dst", //12
            "ip", //13
            "ip.proto", //14
            "ip.src_host", //15
            "ip.dst_host",//16
            "tcp.port",//17
            "udp.port",//18
            "ipv6", // 19
            "ipv6.addr", // 20
            "ipv6.src", // 21
            "ipv6.dst",// 22
            "http.host", // 23
            "dns.qry.name", // 24
            "tcp.stream", //25
            "tcp.srcport", // 26
            "tcp.dstport", //27
            "udp.srcport", // 28
            "udp.dstport", //29
            "_ws.col.info" //30
    };

    /** Appended by the producer after the tshark columns, in this order. */
    public final static String[] TRAILER_FIELDS = new String[]{
            "username", //31
            "hostname", //32
            "filterCode", //33
            "fromPcap", //34
            "pcapFile" //35
    };

    /** Number of tab separated columns in a well formed dtm-package record. */
    public static final int FIELD_COUNT = TSHARK_FIELDS.length + TRAILER_FIELDS.length;

    /** Full column list, tshark columns followed by the trailer. */
    public final static String[] fields = concat(TSHARK_FIELDS, TRAILER_FIELDS);

    static {
        if (TSHARK_FIELDS.length != WS_COL_INFO + 1
                || TRAILER_FIELDS.length != PCAP_FILE - WS_COL_INFO
                || FIELD_COUNT != PCAP_FILE + 1) {
            throw new IllegalStateException("PackageFields layout is inconsistent: "
                    + TSHARK_FIELDS.length + " tshark fields + " + TRAILER_FIELDS.length
                    + " trailer fields do not match the index constants (PCAP_FILE=" + PCAP_FILE
                    + "). Update the names and the constants together.");
        }
    }

    private static String[] concat(String[] first, String[] second){
        String[] all = new String[first.length + second.length];
        System.arraycopy(first, 0, all, 0, first.length);
        System.arraycopy(second, 0, all, first.length, second.length);
        return all;
    }

}
