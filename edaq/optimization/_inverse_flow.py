"""Small reference flow/loss implementation. No optimizer, trainer, or EM entrypoint."""

import numpy as np
import torch
from torch import nn
from torch.nn import functional


class ConditionalRealNVP(nn.Module):
    def __init__(self, dimension=9, conditions=5, blocks=6, width=64):
        super().__init__()
        self.dimension = dimension
        self.conditions = conditions
        self.nets = nn.ModuleList()
        for i in range(blocks):
            self.register_buffer("mask_" + str(i), ((torch.arange(dimension) + i) % 2).float())
            output = nn.Linear(width, 2 * dimension)
            net = nn.Sequential(
                nn.Linear(dimension + conditions, width),
                nn.SiLU(),
                nn.Linear(width, width),
                nn.SiLU(),
                output,
            )
            nn.init.zeros_(output.weight)
            nn.init.zeros_(output.bias)
            self.nets.append(net)

    def _couple(self, x, condition, i, inverse=False):
        mask = getattr(self, "mask_" + str(i))
        fixed = x * mask
        s, t = self.nets[i](torch.cat((fixed, condition), dim=-1)).chunk(2, dim=-1)
        s = 1.5 * torch.tanh(s) * (1 - mask)
        t = t * (1 - mask)
        if inverse:
            return fixed + (1 - mask) * (x - t) * torch.exp(-s), -s.sum(-1)
        return fixed + (1 - mask) * (x * torch.exp(s) + t), s.sum(-1)

    def forward(self, unit_geometry, standardized_condition):
        if not bool(((unit_geometry > 0) & (unit_geometry < 1)).all()):
            raise ValueError("Unit geometries must be strictly interior; do not silently clip.")
        q = torch.log(unit_geometry) - torch.log1p(-unit_geometry)
        logdet = (-torch.log(unit_geometry) - torch.log1p(-unit_geometry)).sum(-1)
        for i in range(len(self.nets)):
            q, ld = self._couple(q, standardized_condition, i)
            logdet = logdet + ld
        return q, logdet

    def inverse(self, z, standardized_condition):
        q = z
        logdet = torch.zeros(z.shape[:-1], dtype=z.dtype, device=z.device)
        for i in reversed(range(len(self.nets))):
            q, ld = self._couple(q, standardized_condition, i, inverse=True)
            logdet = logdet + ld
        logdet = logdet + (-functional.softplus(q) - functional.softplus(-q)).sum(-1)
        return torch.sigmoid(q), logdet


class Quadratic(nn.Module):
    center: torch.Tensor
    beta: torch.Tensor
    ymean: torch.Tensor
    ii: torch.Tensor
    jj: torch.Tensor

    def __init__(self, center, beta, ymean):
        super().__init__()
        for name, x in [("center", center), ("beta", beta), ("ymean", ymean)]:
            self.register_buffer(name, torch.as_tensor(x, dtype=torch.float32))
        i, j = np.triu_indices(9)
        self.register_buffer("ii", torch.tensor(i))
        self.register_buffer("jj", torch.tensor(j))

    def forward(self, u):
        w = 2 * u - 1
        phi = torch.cat([w, w[..., self.ii] * w[..., self.jj]], dim=-1)
        return (phi - self.center) @ self.beta + self.ymean
