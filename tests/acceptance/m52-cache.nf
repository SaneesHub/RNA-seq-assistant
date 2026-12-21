// An isolated cache probe. Fingerprint two real, local study tables independently.
nextflow.enable.dsl = 2

process CHECK_TABLE {
    tag "$table"
    cache 'deep'
    input:
    path table
    output:
    path "*.sha256"
    script:
    """
    sha256sum '$table' > '${table}.sha256'
    """
}

workflow {
    CHECK_TABLE(Channel.fromPath("inputs/*.tsv", checkIfExists: true))
}
