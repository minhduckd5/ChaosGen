# Same names as the lab module, so its terraform.tfvars and .env can be passed in unchanged (-var-file).
variable "proxmox_api_endpoint" { type = string }
variable "proxmox_api_token" {
  type      = string
  sensitive = true
}
variable "proxmox_insecure" {
  type    = bool
  default = true
}
variable "proxmox_node" {
  type    = string
  default = "pve"
}
variable "proxmox_ssh_agent" {
  type    = bool
  default = true
}
variable "proxmox_ssh_username" {
  type    = string
  default = "root"
}
variable "proxmox_ssh_password" {
  type      = string
  default   = null
  sensitive = true
}
variable "disk_datastore" {
  type    = string
  default = "HDD-LVM"
}
variable "network_bridge" {
  type    = string
  default = "vmbr0"
}
variable "gateway_ip" { type = string }
variable "ip_prefix" { type = string }
variable "dns_servers" {
  type    = list(string)
  default = ["8.8.8.8", "1.1.1.1"]
}
# Accepted from the lab tfvars but unused: this VM gets its own key below.
variable "ssh_public_key_path" {
  type    = string
  default = ""
}
variable "vm_id" {
  type    = number
  default = 240
  validation {
    condition     = var.vm_id >= 240 && var.vm_id <= 249
    error_message = "Throwaway fault VMs use ids 240-249, away from the lab (210-220) and Plan12 (230-232)."
  }
}
variable "vm_public_key_path" {
  type    = string
  default = "~/.ssh/aio_fault_vm_ed25519.pub"
}
