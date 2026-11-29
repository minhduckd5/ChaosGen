# Throwaway VM for the Bare Metal fault executor's live checks (ADR H1-H4). Own state: it never touches the lab module.
terraform {
  required_version = ">= 1.5.0"
  required_providers {
    proxmox = {
      source  = "bpg/proxmox"
      version = ">= 0.69.1"
    }
  }
}

provider "proxmox" {
  endpoint  = var.proxmox_api_endpoint
  api_token = var.proxmox_api_token
  insecure  = var.proxmox_insecure
  ssh {
    agent    = var.proxmox_ssh_agent
    username = var.proxmox_ssh_username
    password = var.proxmox_ssh_password
  }
}

resource "proxmox_virtual_environment_vm" "fault_test" {
  name          = "aio-fault-test"
  vm_id         = var.vm_id
  node_name     = var.proxmox_node
  description   = "Throwaway target for AIO aio-fault live checks. Safe to destroy."
  tags          = ["aio-throwaway"]
  on_boot       = false
  scsi_hardware = "virtio-scsi-pci"

  operating_system { type = "l26" }
  agent { enabled = false }
  cpu {
    cores = 2
    type  = "x86-64-v2-AES"
  }
  memory { dedicated = 2048 }
  network_device {
    bridge = var.network_bridge
    model  = "virtio"
  }
  disk {
    datastore_id = var.disk_datastore
    # The lab module owns this image file; referenced by id so destroying this VM never deletes it.
    file_id   = "local:iso/noble-server-cloudimg-amd64.img"
    interface = "scsi0"
    size      = 12
  }
  initialization {
    user_account {
      username = "vagrant"
      keys     = [trimspace(file(pathexpand(var.vm_public_key_path)))]
    }
    ip_config {
      ipv4 {
        address = "${var.ip_prefix}.${var.vm_id}/24"
        gateway = var.gateway_ip
      }
    }
    dns { servers = var.dns_servers }
  }
}

output "ip" { value = "${var.ip_prefix}.${var.vm_id}" }
