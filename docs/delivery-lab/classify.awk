BEGIN { relevant=0; failed=0 }
$0 == "AGU_LOGREAD_FAILED" { failed=1; next }
{
    line=tolower($0)
    if (line !~ /(ssl|tls|sync|network|certificate|webrequest)/) next
    relevant++
    if (line ~ /self[-_ ]signed/) count["certificate_self_signed"]++
    if (line ~ /issuer certificate.*(not.*found|missing)|unable to get.*issuer/) count["certificate_issuer_missing"]++
    if (line ~ /host.?name.*(mismatch|not.*match)|host name did not match/) count["certificate_hostname_mismatch"]++
    if (line ~ /certificate.*not yet valid/) count["certificate_not_yet_valid"]++
    if (line ~ /certificate.*expired/) count["certificate_expired"]++
    if (line ~ /certificate.*(untrusted|not trusted)|unknown.ca/) count["certificate_untrusted"]++
    if (line ~ /invalid.ca|ca.certificate.*invalid|certificate.*signature.*invalid/) count["certificate_invalid_ca_or_signature"]++
    if (line ~ /(ssl|tls).*handshake.*fail/) count["tls_handshake_failed"]++
    if (line ~ /webrequesterr/) count["web_request_error"]++
    if (line ~ /failedsync/) count["sync_failed"]++
    if (line ~ /hostnotfounderror|host not found/) count["dns_failure"]++
    if (line ~ /connectionrefusederror|connection refused/) count["connection_refused"]++
    if (line ~ /timeouterror|timed out/) count["timeout"]++
}
END {
    if (failed) print "status=log_unavailable"
    else print "status=filtered"
    print "relevant_log_lines=" relevant
    for (label in count) print label "=" count[label]
    if (failed) exit 1
}
