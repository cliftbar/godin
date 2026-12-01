// rss: owns odin's database schema and ingests the NHC Atlantic RSS feed.
//
//	rss                    apply pending migrations, then ingest new advisories into odin.nhc_rss
//	rss migrate            apply pending migrations only
//	rss migrate status     list migrations and whether each is applied
//	rss dry-run            parse the feed and print it; no database
//
// Configuration: DATABASE_URL.
package main

import (
	"context"
	"fmt"
	"log"
	"os"
	"strings"

	"github.com/jmoiron/sqlx"

	"godin/db"
	"godin/hurricane/nhc"
)

func main() {
	log.SetFlags(0)
	ctx := context.Background()
	args := strings.Join(os.Args[1:], " ")

	if args == "dry-run" {
		if _, err := nhc.ParseFeed(ctx); err != nil {
			log.Fatal(err)
		}
		return
	}
	if args != "" && args != "migrate" && args != "migrate status" {
		fmt.Fprintln(os.Stderr, "usage: rss [migrate [status] | dry-run]")
		os.Exit(2)
	}

	d, err := db.Open(ctx)
	if err != nil {
		log.Fatal(err)
	}
	defer d.Close()

	if args == "migrate status" {
		if err := db.Status(ctx, d); err != nil {
			log.Fatal(err)
		}
		return
	}
	if err := db.Migrate(ctx, d); err != nil {
		log.Fatal(err)
	}
	if args == "migrate" {
		return
	}

	storms, err := nhc.ParseFeed(ctx)
	if err != nil {
		log.Fatal(err)
	}
	if err := nhc.Save(ctx, sqlx.NewDb(d, "pgx"), storms); err != nil {
		log.Fatal(err)
	}
}
