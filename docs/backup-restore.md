# DB Backup aur Restore

Step 9 item 4. Roz raat 2:00 baje IST GitHub Actions
(`.github/workflows/db-backup.yml`) Neon database ka backup banata
hai, encrypt karke artifact me rakhta hai. Aakhri 14 din ke backup
rehte hain, purane apne aap delete ho jate hain. Repo public hai,
isliye bina encrypt wali file kabhi upload nahi hoti.

Neon free plan par pichhle 6 ghante ka point-in-time restore pehle
se milta hai — turant ki galti ke liye wahi kaafi hai. Ye roz wala
backup usse purane data ke liye hai.

## Secrets (GitHub repo Settings > Secrets and variables > Actions)

- `DATABASE_URL` — Neon dashboard se connection string. Pooling
  OFF wala (direct) connection lo, pg_dump pooled connection par
  atak sakta hai.
- `BACKUP_PASSPHRASE` — khud banaya hua lamba passphrase. Kahin
  safe jagah likh kar rakho. Ye kho gaya to saare encrypted backup
  bekaar ho jayenge, koi wapas nahi la sakta.

Dono ki value chat, code ya commit me kabhi nahi.

## Restore kaise karein

1. GitHub repo > Actions > db-backup > jis din ka backup chahiye
   wo run kholo > neeche Artifacts se `db-backup-encrypted`
   download karo.
2. Hash jaancho (file badli/kharab to nahi):
   `sha256sum -c wa-backup-<stamp>.tar.gz.enc.sha256`
3. Decrypt karo (passphrase puchega, screen par nahi dikhega):
   `openssl enc -d -aes-256-cbc -pbkdf2 -iter 200000 -in wa-backup-<stamp>.tar.gz.enc -out backup.tar.gz`
4. Khol lo: `tar -xzf backup.tar.gz` — andar
   `wa-backup-<stamp>.dump` aur uski `.sha256` manifest milegi.
5. `DATABASE_URL` env set karke pehle verify, phir restore:
   - `python scripts/db_backup.py verify wa-backup-<stamp>.dump`
   - `python scripts/db_backup.py restore wa-backup-<stamp>.dump --yes`

Restore maujooda data par likhta hai. Script pehle maujooda DB ka
safety backup khud banata hai, aur hash match na ho to ruk jata
hai. Restore ke baad app restart karke `/health` jaancho.

## Interview me ek line

"Roz raat automatic encrypted backup GitHub Actions se banta hai,
14 din retention ke saath, aur Neon ka 6 ghante ka point-in-time
restore turant ki galti ke liye hai — data safe, kharcha zero."
