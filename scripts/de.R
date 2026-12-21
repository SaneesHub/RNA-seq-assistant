# Isolated DESeq2 fit for two groups using tximport length-scaled counts.
suppressPackageStartupMessages(library(DESeq2))
suppressPackageStartupMessages(library(tximport))
read_matrix <- function(name) {
  d <- read.delim(name, check.names = FALSE, row.names = 1, stringsAsFactors = FALSE)
  if ("gene_name" %in% names(d)) d$gene_name <- NULL
  as.matrix(d)
}
meta <- read.delim("design.tsv", check.names=FALSE, row.names=1, stringsAsFactors=FALSE)
meta$condition <- factor(meta$condition, levels=unique(meta$condition))
meta$subject <- factor(meta$subject)
paired <- anyDuplicated(meta$subject) > 0
formula <- if (paired) ~ subject + condition else ~ condition
counts <- read_matrix("counts.tsv")
stopifnot(!anyDuplicated(colnames(counts)),setequal(rownames(meta),colnames(counts)),
          all(is.finite(counts)),all(counts >= 0))
txi <- list(counts=counts[,rownames(meta),drop=FALSE], countsFromAbundance="lengthScaledTPM")
dds <- DESeqDataSetFromTximport(txi, colData=meta, design=formula)
dds <- DESeq(dds,quiet=TRUE)
res <- results(dds,contrast=c("condition",levels(meta$condition)[2],levels(meta$condition)[1]),
               alpha=as.numeric(commandArgs(trailingOnly=TRUE)[1]))
save_table <- function(x,path) {
  write.table(data.frame(gene_id=rownames(x),x,check.names=FALSE),path,quote=FALSE,
              row.names=FALSE,sep="\t")
}
save_table(as.data.frame(res),"de.tsv")
save_table(assay(varianceStabilizingTransformation(dds,blind=FALSE)),"expression.tsv")
capture.output(sessionInfo(),file="R-session.txt")
