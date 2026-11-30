#!/bin/bash
# Capture packets with tshark and produce tab-separated lines to Kafka.
#
# RECORD LAYOUT - one dtm-package record is:
#   the TSHARK_FIELDS below (tshark -e columns)  +  the five trailer columns
#   username, hostname, filterCode, fromPcap, pcapFile
# exactly as TsharkProcessImpl / TsharkOneProcessImpl / ToolProcessManager append them on the Java
# capture path. Consumers address the columns through ro.simavi.sphinx.util.PackageFields and read
# up to PCAP_FILE (index 35), so a record must carry PackageFields.FIELD_COUNT columns.
#
# Emitting only the 31 tshark columns (no trailer) is what made every consumer that reads HOSTNAME
# (BlackWeb, MassiveDataProcessing, TcpAnalysisFlags, PortCatalogue, tshark statistics) throw
# ArrayIndexOutOfBounds - silently, because KafkaHandler dropped the record as "poison".
#
# KafkaHandler.receiveMessage() does: message.split("\t", -1) and rejects any record whose length
# is not PackageFields.FIELD_COUNT.

set -euo pipefail

# Keep in step with PackageFields.TSHARK_FIELDS and dtm.tool.tshark.fields in application.properties.
TSHARK_FIELDS=(
  frame.number
  frame.time_delta
  frame.time
  frame.interface_name
  frame.interface_id
  frame.interface_description
  frame.cap_len
  frame.len
  frame.protocols
  eth.src
  eth.dst
  ip.src
  ip.dst
  ip
  ip.proto
  ip.src_host
  ip.dst_host
  tcp.port
  udp.port
  ipv6
  ipv6.addr
  ipv6.src
  ipv6.dst
  http.host
  dns.qry.name
  tcp.stream
  tcp.srcport
  tcp.dstport
  udp.srcport
  udp.dstport
  _ws.col.Info
)

# username, hostname, filterCode, fromPcap, pcapFile
TRAILER_FIELD_COUNT=5

# Must equal PackageFields.FIELD_COUNT (PackageFields.PCAP_FILE + 1).
EXPECTED_FIELD_COUNT=36

PRODUCED_FIELD_COUNT=$(( ${#TSHARK_FIELDS[@]} + TRAILER_FIELD_COUNT ))
if [ "${PRODUCED_FIELD_COUNT}" -ne "${EXPECTED_FIELD_COUNT}" ]; then
  echo "FATAL: capture.sh would emit ${PRODUCED_FIELD_COUNT} fields (${#TSHARK_FIELDS[@]} tshark + ${TRAILER_FIELD_COUNT} trailer)," \
       "but PackageFields.FIELD_COUNT is ${EXPECTED_FIELD_COUNT}. Fix the field list and the Java constants together." >&2
  exit 1
fi

IFACE="${CAPTURE_INTERFACE:-any}"
BROKER="${KAFKA_BROKER:-localhost:9092}"
TOPIC="${KAFKA_TOPIC:-dtm-package}"

# These two land in PackageFields.USERNAME / HOSTNAME and are what the per-user traffic statistics
# group by. With network_mode: host the container still has its own UTS namespace, so `hostname`
# returns the container id - set CAPTURE_HOSTNAME to the monitored host's name to make the rows
# line up with what DTM itself reports (NetworkHelper.getHostName()).
CAPTURE_USERNAME="${CAPTURE_USERNAME:-$(id -un 2>/dev/null || echo root)}"
CAPTURE_HOSTNAME="${CAPTURE_HOSTNAME:-$(hostname)}"

# Real tabs, not the two-character \t that a double-quoted bash string would keep.
printf -v TRAILER '%s\t%s\t%s\t%s\t%s' "${CAPTURE_USERNAME}" "${CAPTURE_HOSTNAME}" "NO_FILTER_CODE" "0" "N"

FIELD_ARGS=()
for field in "${TSHARK_FIELDS[@]}"; do
  FIELD_ARGS+=(-e "${field}")
done

echo "tshark capture starting: interface=${IFACE} broker=${BROKER} topic=${TOPIC}" \
     "fields=${PRODUCED_FIELD_COUNT} user=${CAPTURE_USERNAME} host=${CAPTURE_HOSTNAME}"

# Wait a few seconds for the interface to be ready
sleep 3

tshark -l -n -i "${IFACE}" \
  -T fields \
  "${FIELD_ARGS[@]}" \
  -E separator=/t \
  -E quote=n \
  -E occurrence=f \
  2>/dev/null \
  | awk -v trailer="${TRAILER}" '{ print $0 "\t" trailer; fflush() }' \
  | kcat -P -b "${BROKER}" -t "${TOPIC}"
