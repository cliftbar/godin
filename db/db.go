// Package db connects to odin's database and owns its schema.
//
// The schema is defined only here: SQL migrations in migrations/, embedded in the binary and applied
// with pressly/goose (each migration in a transaction, a Postgres advisory lock so concurrent runs
// wait). The Python side of odin does no DDL.
package db

import (
	"context"
	"database/sql"
	"embed"
	"errors"
	"fmt"
	"io/fs"
	"log"
	"os"
	"time"

	_ "github.com/jackc/pgx/v5/stdlib" // database/sql driver "pgx"
	"github.com/pressly/goose/v3"
	"github.com/pressly/goose/v3/lock"
)

// versionTable records applied migrations. public exists in every database, before odin's schema does.
const versionTable = "public.goose_db_version"

//go:embed migrations/*.sql
var embedded embed.FS

// Open connects with DATABASE_URL (postgresql://user:password@host:port/db?sslmode=...).
func Open(ctx context.Context) (*sql.DB, error) {
	url := os.Getenv("DATABASE_URL")
	if url == "" {
		return nil, errors.New("DATABASE_URL is not set")
	}
	d, err := sql.Open("pgx", url)
	if err != nil {
		return nil, fmt.Errorf("database config: %w", err) // pgx redacts the password in its errors
	}
	ctx, cancel := context.WithTimeout(ctx, 30*time.Second)
	defer cancel()
	if err := d.PingContext(ctx); err != nil {
		_ = d.Close()
		return nil, fmt.Errorf("connect to database: %w", err)
	}
	return d, nil
}

func provider(d *sql.DB) (*goose.Provider, error) {
	fsys, err := fs.Sub(embedded, "migrations")
	if err != nil {
		return nil, err
	}
	locker, err := lock.NewPostgresSessionLocker()
	if err != nil {
		return nil, err
	}
	// Schema-qualified: unqualified, goose's table would follow search_path ("$user", public), landing
	// in public before migration 1 creates schema odin and in odin after it, so a second run would
	// miss the first run's history.
	return goose.NewProvider(goose.DialectPostgres, d, fsys,
		goose.WithSessionLocker(locker), goose.WithTableName(versionTable))
}

// Migrate applies any pending migrations, then refuses to continue if the database is at a version
// this build doesn't know (it was migrated by newer code).
func Migrate(ctx context.Context, d *sql.DB) error {
	p, err := provider(d)
	if err != nil {
		return fmt.Errorf("migrations: %w", err)
	}
	results, err := p.Up(ctx)
	for _, r := range results {
		log.Printf("migrated %s in %s", r.Source.Path, r.Duration.Round(time.Millisecond))
	}
	if err != nil {
		return fmt.Errorf("migrate: %w", err)
	}
	current, err := p.GetDBVersion(ctx)
	if err != nil {
		return fmt.Errorf("schema version: %w", err)
	}
	sources := p.ListSources()
	latest := sources[len(sources)-1].Version
	if current > latest {
		return fmt.Errorf("database schema is at version %d, newer than this build's %d: deploy newer code", current, latest)
	}
	log.Printf("schema at version %d (%d migration(s) applied this run)", current, len(results))
	return nil
}

// Status prints each migration and whether it's applied.
func Status(ctx context.Context, d *sql.DB) error {
	p, err := provider(d)
	if err != nil {
		return err
	}
	statuses, err := p.Status(ctx)
	if err != nil {
		return err
	}
	for _, s := range statuses {
		applied := "pending"
		if s.State == goose.StateApplied {
			applied = "applied " + s.AppliedAt.UTC().Format(time.RFC3339)
		}
		fmt.Printf("%5d  %-40s %s\n", s.Source.Version, s.Source.Path, applied)
	}
	return nil
}
