# Capture the dependency closure from the immutable M0 image without network access.
options(warn = 1)
db <- installed.packages(fields = c("biocViews", "Repository", "License"))
roots <- c("DESeq2", "tximport", "matrixStats")
deps <- tools::package_dependencies(roots, db = db, recursive = TRUE)
ids <- sort(unique(c(roots, unlist(deps))))
ids <- ids[is.na(db[ids, "Priority"])]
records <- lapply(ids, function(id) {
  item <- list(Package = id, Version = unname(db[id, "Version"]))
  if (!is.na(db[id, "biocViews"])) {
    item$Source <- "Bioconductor"
  } else {
    item$Source <- "Repository"
    item$Repository <- "CRAN"
  }
  item
})
names(records) <- ids
lock <- list(R = list(Version = as.character(getRversion()),
                     Repositories = list(list(Name = "CRAN", URL = "https://cloud.r-project.org"))),
             Bioconductor = list(Version = "3.20"), Packages = records)
if (identical(commandArgs(trailingOnly = TRUE), "licenses")) {
  write.table(db[ids, c("Package", "Version", "License")], file = stdout(),
              sep = "\t", quote = FALSE, row.names = FALSE)
} else {
  cat(jsonlite::toJSON(lock, auto_unbox = TRUE, pretty = TRUE), "\n", sep = "")
}
