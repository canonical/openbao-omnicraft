ui            = true
cluster_addr  = "https://127.0.0.1:8201"
api_addr      = "https://127.0.0.1:8200"
disable_mlock = true

storage "pebbledb" {
  path = "/openbao/data"
}

listener "tcp" {
  address       = "[::]:8200"
  tls_disable = true
}
