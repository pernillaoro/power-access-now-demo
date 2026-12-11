# Hosting on Nebius AI Cloud

The app runs on one small CPU-only Nebius Compute virtual machine (VM), with
three Docker containers: Caddy (web server, ports 80/443), the FastAPI app,
and PostgreSQL.

```
browser ──► Caddy :80/:443 ──► api :8000 ──► db (PostgreSQL)
```

## Current deployment

| | |
|---|---|
| URL | http://66.201.7.61/ |
| Server | `energyfix-vm`: `cpu-d3`, `2vcpu-8gb`, Ubuntu 24.04, 30 GiB disk, static IP |
| Region / project | `eu-west1` (Paris), `default-project-eu-west1` |
| Network | `energyfix-net` / `energyfix-subnet` (default security group: all traffic allowed) |
| SSH | `ssh ukachi@66.201.7.61` |
| Redeploy | `deploy/deploy.sh ukachi@66.201.7.61` |

Why eu-west1 and not eu-north1 (Finland): new accounts get a quota of **0 non-GPU
vCPUs in eu-north1**, but 200 in eu-west1. Ask Nebius support to raise the
eu-north1 quota if you want to move there.

## 1. Claim the credits

One person on the team claims the team's Nebius Cloud Compute credits with the
team code from the hackathon. **Don't commit the code to this repo.**

## 2. Create the VM

In the Nebius console: **Compute → Virtual machines → Create resource → Virtual machine**.

| Setting | Value |
|---|---|
| Platform | Without GPUs: `cpu-d3` (`cpu-e2` only exists in eu-north1) |
| Preset | `2vcpu-8gb` (smallest, plenty for this app) |
| Region | `eu-west1`. Check your quota first: `nebius quotas quota-allowance list --parent-id <tenant-id>` and look at `compute.instance.non-gpu.vcpu` |
| Boot disk image | Ubuntu 24.04 (`ubuntu24.04-driverless`), 30 GiB is enough |
| Public IP | **Auto assign static IP**. A dynamic IP is lost if the VM is stopped for over an hour. |
| Access | A username (not `root` or `admin`) and your SSH public key (`cat ~/.ssh/id_ed25519.pub`) |

A new network's default security group allows all traffic, so ports 22, 80
and 443 are already open. Only Caddy publishes ports; the API and Postgres are
not reachable from outside.

Check you can log in:

```bash
ssh <username>@<public-ip>
```

## 3. Deploy

From your own machine, in this repo:

```bash
deploy/deploy.sh <username>@<public-ip>
```

This copies the code to `/opt/energyads` on the VM. It installs Docker
(the Ubuntu image does **not** include it), creates `/opt/energyads/.env` with a random database password, then
starts everything. The first start loads the sample data. Open
`http://<public-ip>/` when it finishes.

Run the same command again to deploy new code. The database is kept between
deploys.

## 4. Optional: HTTPS with a domain

Point a DNS `A` record at the VM's IP. Then on the VM:

```bash
cd /opt/energyads
sed -i 's/^SITE_ADDRESS=.*/SITE_ADDRESS=map.example.se/' .env
sudo docker compose up -d
```

Caddy gets a free certificate automatically.

## Useful commands (on the VM)

```bash
cd /opt/energyads
sudo docker compose logs -f api                       # app logs
sudo docker compose exec api python -m app.seed --reset   # wipe and reload sample data
sudo docker compose down                              # stop (data is kept)
```

## Costs

Stop the VM in the console when you aren't using it. A stopped VM doesn't use
compute credits, though its disk and static IP may still be billed.

Reference: [Nebius docs: virtual machines](https://docs.nebius.com/compute/virtual-machines/create),
[VM types](https://docs.nebius.com/compute/virtual-machines/types),
[networking](https://docs.nebius.com/compute/virtual-machines/network).
