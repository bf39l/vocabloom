package sidecar

import (
	"context"
	"fmt"
	"time"

	"github.com/bf39l/vocabloom/go/internal/domain"
	"github.com/bf39l/vocabloom/go/internal/ports"
)

// ManagedProvider lazily starts the owned sidecar before the first generation and
// degrades honestly when it cannot: coordinator-level NOT_FOUND with a caveat,
// never a fabricated draft (plan §10 lifecycle discipline).
type ManagedProvider struct {
	mgr    *Manager
	client *Client
}

var _ ports.LLMProvider = (*ManagedProvider)(nil)

func NewManagedProvider(mgr *Manager, socketPath string, timeoutSeconds float64) *ManagedProvider {
	return &ManagedProvider{
		mgr:    mgr,
		client: NewClient(socketPath, secondsToDuration(timeoutSeconds), mgr.profile.ChatTemplateKwargs),
	}
}

func secondsToDuration(s float64) time.Duration { return time.Duration(s * float64(time.Second)) }

// ensureRunning starts the sidecar once; repeated calls are cheap state checks.
func (p *ManagedProvider) ensureRunning(ctx context.Context) error {
	if p.mgr.State() == StateRunning {
		p.client.SetAPIKey(p.mgr.APIKey()) // key rotates per launch
		return nil
	}
	if err := p.mgr.Start(ctx); err != nil {
		return &domain.ProviderError{Msg: fmt.Sprintf("local sidecar unavailable: %v", p.mgr.LastError())}
	}
	p.client.SetAPIKey(p.mgr.APIKey())
	return nil
}

func (p *ManagedProvider) Generate(ctx context.Context, req domain.GenerationRequest, out any) error {
	if err := p.ensureRunning(ctx); err != nil {
		return err
	}
	return p.client.Generate(ctx, req, out)
}

func (p *ManagedProvider) GenerateWithReasoning(ctx context.Context, req domain.GenerationRequest, out any) (*string, error) {
	if err := p.ensureRunning(ctx); err != nil {
		return nil, err
	}
	return p.client.GenerateWithReasoning(ctx, req, out)
}

func (p *ManagedProvider) Close() error { return p.mgr.Stop() }

// WithSeams injects test seams; production keeps the default spawn/probe.
func (m *Manager) WithSeams(spawn SpawnFn, probe ProbeFn) *Manager {
	m.spawn = spawn
	m.probe = probe
	return m
}
